from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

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

from server.core import AgentState
from server.core.session_manager import SessionManager
from server.engine.loop import AgentLoop, TickResult


class _StubSessionMemory:
    def get_recent_history(self, session_id: str):
        return []

    def add_terminal_event(self, *args, **kwargs):
        return None

    def add_edit_event(self, *args, **kwargs):
        return None


class TestLoopCompletionGuards(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.temp_root = Path(self.temp_dir.name)
        self.project_root = self.temp_root / "project"
        self.relay_dir = self.temp_root / "relay"
        self.project_root.mkdir(parents=True, exist_ok=True)
        self.relay_dir.mkdir(parents=True, exist_ok=True)
        self.session_manager = SessionManager(relay_dir=str(self.relay_dir))
        self.session = self.session_manager.create_session(project_path=str(self.project_root))
        self.session_manager.transition_to(self.session.session_id, AgentState.THINKING, "test setup")

    def _make_loop(self, request: str) -> AgentLoop:
        async def _llm_callback(prompt: str, context: dict):
            return {
                "text": "Done.",
                "content_parts": [{"type": "text", "text": "Done."}],
                "native_tool_calls": [],
                "finish_reason": "STOP",
            }

        loop = AgentLoop(
            session_id=self.session.session_id,
            session_manager=self.session_manager,
            session_memory=_StubSessionMemory(),
            llm_callback=_llm_callback,
            project_root=str(self.project_root),
        )
        loop._current_context = {"user_message": request}
        loop._original_request = request
        loop.original_user_request = request
        return loop

    def test_short_stop_after_create_file_completes_cleanly(self):
        loop = self._make_loop("Create a new file and tell me when you are done.")
        loop._completed_operations["read_file"].add("README.md")
        loop._completed_operations["create_file"].add("demo.txt")

        result = asyncio.run(
            loop._tick_thinking(self.session_manager.get_session(self.session.session_id))
        )

        self.assertEqual(TickResult.COMPLETE, result)
        self.assertEqual(0, getattr(loop, "_forced_continuation_count", 0))

    def test_short_stop_text_resets_thought_loop_counter(self):
        loop = self._make_loop("Give me a brief final answer.")

        result = asyncio.run(
            loop._tick_thinking(self.session_manager.get_session(self.session.session_id))
        )

        self.assertEqual(TickResult.COMPLETE, result)
        self.assertEqual(0, loop._consecutive_thought_count)

    def test_verification_turn_is_treated_as_read_only_completion(self):
        loop = self._make_loop("Is this fixed?")
        loop._completed_operations["read_file"].add("demo.py")

        result = asyncio.run(
            loop._tick_thinking(self.session_manager.get_session(self.session.session_id))
        )

        self.assertEqual(TickResult.COMPLETE, result)
        self.assertEqual(0, getattr(loop, "_forced_continuation_count", 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
