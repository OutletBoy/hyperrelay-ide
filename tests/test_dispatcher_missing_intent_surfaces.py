"""
SB-3.10 (Tranche 3 Group G3 / C15 V2) regression -- 4 missing-intent
BCG-Tier-1 surfaces verified post-hoc.

Per CLAUDE.md §4.5.10 + §4.5.7, four model-facing instructional strings
in tool_dispatcher.py and brief_tool.py were inventoried as missing from
the dispatcher plan's Clean-Room Gates intent table during the SB-3.10
audit. Each was independently re-audited under §4.5.7 Stage 2 (5
criteria) by both the orchestrator (research session) and the implementer
(this test's author, in compare-side role per §4.5.9 paragraph 3) and
both verdicts converged on verify-post-hoc PASS -- the existing strings
remain intact.

These tests assert that the existing strings continue to SATISFY their
documented behavioral intents. They use conceptual matchers (substring
presence of variables, conceptual markers, delimiters) rather than full
phrase pinning -- per CLAUDE.md §13 test-discipline guidance the tests
are intended to lock the BEHAVIORAL CONTRACT, not the literal wording.
A future BCG-isolated rewrite of any string is permitted without
breaking these tests, provided the rewrite still satisfies the intent.

Surface coverage:
    T1-E -- tool_dispatcher.py validate-stage exception path
    T1-L -- brief_tool.py _build_summarizer_config user-message template
    T1-M -- brief_tool.py execute() summarizer-not-configured branch
    T1-N -- brief_tool.py execute() empty-response branch

Each test triggers the corresponding code path and asserts that the
emitted string carries the conceptual markers required by the intent.
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    SessionPermConfig,
)
from server.engine_rebuild.stream_events import ToolUseBlock, TurnComplete
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.engine_rebuild.tools import brief_tool as brief_tool_module
from server.engine_rebuild.tools.brief_tool import (
    BriefTool,
    _build_summarizer_config,
)


# ----------------------------------------------------------------------
# Test doubles + fixture helpers
# ----------------------------------------------------------------------

class _ValidateRaisesTool(BaseTool):
    """A tool whose validate() raises an unhandled exception."""

    @property
    def name(self) -> str:
        return "t1e_validate_raises"

    def description(self) -> str:
        return "SB-3.10 sentinel: validate() always raises."

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        raise RuntimeError("SB-3.10 validator boom")

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        # Unreachable -- validate() short-circuits.
        return ToolResult(content="unreachable")


def _make_context() -> ToolContext:
    return ToolContext(
        session_id="sb-3.10-test",
        agent_id="test-agent",
        working_dir=str(_PROJECT_ROOT),
    )


def _make_permission_engine(tool_names: list[str], *, yolo: bool = True) -> PermissionEngine:
    return PermissionEngine(
        SessionPermConfig(
            working_dir=str(_PROJECT_ROOT),
            yolo_mode=yolo,
            allowed_tool_ids=frozenset(tool_names),
        )
    )


# ----------------------------------------------------------------------
# Regression suite
# ----------------------------------------------------------------------

class MissingIntentSurfaceTests(unittest.TestCase):
    """Lock the verify-post-hoc behavioral intents for the 4 SB-3.10 surfaces."""

    # -- T1-E: validate-crash message in tool_dispatcher.py ------------------

    def test_t1e_validate_crash_message_satisfies_intent(self) -> None:
        """The dispatcher's validate-stage exception path produces a string that
        (a) indicates the failure was DURING VALIDATION (not execution -- distinct
        from execute_raise), and (b) carries the exception's diagnostic info.
        Conceptual matchers only; no phrase pinning."""
        tool = _ValidateRaisesTool()
        registry = {tool.name: tool}
        perm = _make_permission_engine([tool.name], yolo=True)
        ctx = _make_context()
        call = ToolUseBlock(tool_use_id="t1e1", name=tool.name, input={})

        block, _log = asyncio.run(dispatch_tool_use(call, ctx, registry, perm))

        self.assertTrue(block.is_error, msg=f"expected is_error=True, content={block.content!r}")
        body = block.content
        self.assertIsInstance(body, str)
        self.assertGreater(len(body), 0)

        # (a) Failure was during validation, not execution.
        body_lower = body.lower()
        self.assertIn("validation", body_lower,
                      msg=f"intent T1-E requires the body to identify the failed phase as validation; got {body!r}")

        # (b) Exception's diagnostic info is present. The dispatcher embeds
        # repr(exc) which produces a string containing the exception class
        # name and message text. Either marker is acceptable.
        self.assertTrue(
            ("RuntimeError" in body) or ("SB-3.10 validator boom" in body),
            msg=f"intent T1-E requires the exception's diagnostic info; got {body!r}",
        )

    # -- T1-L: summarizer user-message template in brief_tool.py -------------

    def test_t1l_summarizer_template_satisfies_intent(self) -> None:
        """_build_summarizer_config produces a user_msg whose text carries
        (a) a summarization directive, (b) a length signal referencing
        max_words, and (c) a delimiter pattern around the supplied content.
        Conceptual matchers only; no phrase pinning."""
        ctx = _make_context()
        passage = "A short factual passage about a topic, with multiple sentences. " * 3
        max_words_value = 50

        loop_config = _build_summarizer_config(
            content=passage,
            max_words=max_words_value,
            model_id="claude-sonnet-4-5",  # any registered model id; resolved by get_model_config
            ctx=ctx,
        )
        # Single user message, single text part.
        self.assertEqual(len(loop_config.messages), 1)
        user_msg = loop_config.messages[0]
        self.assertEqual(user_msg["role"], "user")
        text = user_msg["content"][0]["text"]
        text_lower = text.lower()

        # (a) Summarization directive -- accept any of these conceptual verbs.
        self.assertTrue(
            any(marker in text_lower for marker in ("summary", "condense", "summarize")),
            msg=f"intent T1-L requires a summarization directive; got {text!r}",
        )

        # (b) Length signal references max_words value.
        self.assertIn(str(max_words_value), text,
                      msg=f"intent T1-L requires a length signal referencing max_words={max_words_value}; got {text!r}")

        # (c) Delimiter pattern around the supplied content. The implementation
        # uses --- delimiter pairs; verify the pattern is present.
        self.assertIn("---", text,
                      msg=f"intent T1-L requires a delimiter pattern around the content; got {text!r}")

        # The supplied passage itself must appear inside the delimited region.
        self.assertIn(passage, text,
                      msg=f"intent T1-L requires the supplied passage to appear in the user message; got {text!r}")

    # -- T1-M: summarizer-not-configured message in brief_tool.py ------------

    def test_t1m_not_configured_message_satisfies_intent(self) -> None:
        """When _load_relay_config returns a config with no summarizer.model,
        BriefTool.execute() returns a ToolResult whose content carries
        (a) a NOT-CONFIGURED indication, (b) the names of the missing
        configuration key (`summarizer.model`) and the file location
        (`relay/config.json`). Conceptual matchers only."""
        with patch.object(brief_tool_module, "_load_relay_config", lambda: {}):
            tool = BriefTool()
            ctx = _make_context()
            result = asyncio.run(tool.execute(
                params={"content": "irrelevant passage", "max_words": 50},
                ctx=ctx,
            ))

        self.assertTrue(result.is_error, msg=f"expected is_error=True, content={result.content!r}")
        text = result.content
        text_lower = text.lower()

        # (a) NOT-CONFIGURED indication. The implementation phrases this as
        # "is not configured"; accept "not configured" as the conceptual marker.
        self.assertIn("not configured", text_lower,
                      msg=f"intent T1-M requires a not-configured indication; got {text!r}")

        # (b) Missing configuration key name + file location are both named
        # so the model can route the user toward the exact remediation.
        self.assertIn("summarizer.model", text,
                      msg=f"intent T1-M requires the configuration key name `summarizer.model`; got {text!r}")
        self.assertIn("relay/config.json", text,
                      msg=f"intent T1-M requires the configuration file location `relay/config.json`; got {text!r}")

    # -- T1-N: empty summarizer response in brief_tool.py --------------------

    def test_t1n_empty_response_message_satisfies_intent(self) -> None:
        """When run_agent_loop yields a TurnComplete whose result.response_text
        is empty, BriefTool.execute() returns a ToolResult whose content
        carries (a) a clear indication that the SUMMARIZER produced no text,
        distinguishable from the not-configured marker (no `summarizer.model`
        key reference) and from the pipeline-fault marker (no `pipeline raised`
        text). Conceptual matchers only."""

        # Patch _load_relay_config to provide a valid model_id so we reach the
        # empty-response branch (not the not-configured branch).
        async def _empty_run_agent_loop(_loop_config):
            # Yield a TurnComplete whose response_text is empty -- no summary.
            from types import SimpleNamespace
            yield TurnComplete(result=SimpleNamespace(response_text=""))

        valid_config = {"summarizer": {"model": "claude-sonnet-4-5"}}
        with patch.object(brief_tool_module, "_load_relay_config", lambda: valid_config), \
             patch.object(brief_tool_module, "run_agent_loop", _empty_run_agent_loop):
            tool = BriefTool()
            ctx = _make_context()
            result = asyncio.run(tool.execute(
                params={"content": "irrelevant passage", "max_words": 50},
                ctx=ctx,
            ))

        self.assertTrue(result.is_error, msg=f"expected is_error=True, content={result.content!r}")
        text = result.content
        text_lower = text.lower()

        # (a) Clear indication of empty summarizer output.
        self.assertIn("empty", text_lower,
                      msg=f"intent T1-N requires an empty-response indication; got {text!r}")

        # Distinguishable from not-configured (T1-M): no config-key marker present.
        self.assertNotIn("summarizer.model", text,
                         msg=f"intent T1-N must be distinguishable from T1-M; got {text!r}")
        self.assertNotIn("not configured", text_lower,
                         msg=f"intent T1-N must be distinguishable from T1-M; got {text!r}")

        # Distinguishable from pipeline-fault (gamma): no `raised` marker present.
        self.assertNotIn("raised", text_lower,
                         msg=f"intent T1-N must be distinguishable from the gamma pipeline-raised string; got {text!r}")


if __name__ == "__main__":
    unittest.main()
