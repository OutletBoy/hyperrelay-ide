from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from server.engine.context_engine.assembler import assemble_retrieved_context_block
from server.engine.context_engine.entry_builders import build_entries_for_message
from server.engine.context_engine.freshness import derive_file_observations_from_entry
from server.engine.context_engine.rebuild import rebuild_chat_index
from server.engine.context_engine.retrieval import build_recall_query, retrieve_relevant_context
from server.engine.staging import ChangeStatus, StagedFileChange, get_staging_area, remove_staging_area


class TestT86Freshness(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.temp_root = Path(self.temp_dir.name)
        self.project_root = self.temp_root / "project"
        self.relay_dir = self.temp_root / "relay"
        self.chats_dir = self.project_root / "chats"
        self.project_root.mkdir(parents=True, exist_ok=True)
        self.relay_dir.mkdir(parents=True, exist_ok=True)
        self.chats_dir.mkdir(parents=True, exist_ok=True)
        (self.project_root / ".pinpals").mkdir(parents=True, exist_ok=True)
        self.addCleanup(remove_staging_area, "session-stale")
        self.addCleanup(remove_staging_area, "session-staged")
        self.addCleanup(remove_staging_area, "session-missing")
        self.addCleanup(remove_staging_area, "session-unrelated")
        self.addCleanup(remove_staging_area, "session-weak-recall")

    def test_read_tool_recall_derives_observation_signature(self):
        file_path = self._write_project_file(
            "server/engine/context_engine/retrieval.py",
            "def retrieve_relevant_context():\n    return 'ok'\n",
        )
        assistant = self._assistant_read_message(
            message_id="msg_ai_read",
            turn_id=2,
            primary_path="server/engine/context_engine/retrieval.py",
            file_content=file_path.read_text(encoding="utf-8"),
        )
        entries = build_entries_for_message(
            workspace_id="workspace_test",
            chat_file="default.json",
            message=assistant,
            effective_turn_id=2,
        )
        tool_entry = next(entry for entry in entries if entry.kind == "tool_recall")

        observations = derive_file_observations_from_entry(
            tool_entry,
            project_root=str(self.project_root),
        )

        self.assertEqual(1, len(observations))
        observation = observations[0]
        self.assertEqual("server/engine/context_engine/retrieval.py", observation.path)
        self.assertEqual(2, observation.observed_turn_id)
        self.assertEqual("read", observation.observed_via)
        self.assertTrue(observation.observed_hash)
        self.assertGreater(observation.observed_size, 0)
        self.assertGreater(observation.observed_mtime_ns, 0)

    def test_retrieval_warns_when_file_changes_after_observation(self):
        file_path = self._write_project_file(
            "src/demo.py",
            "def demo():\n    return 'before'\n",
        )
        history = [
            self._user_message("msg_user_1", "Read src/demo.py and remember it.", turn_id=1),
            self._assistant_read_message(
                message_id="msg_ai_read",
                turn_id=2,
                primary_path="src/demo.py",
                file_content=file_path.read_text(encoding="utf-8"),
            ),
        ]
        self._write_chat("default.json", history)
        self._rebuild("default.json")

        file_path.write_text("def demo():\n    return 'after'\n", encoding="utf-8")

        selection, assembled = self._retrieve(
            prompt="What is in src/demo.py now?",
            active_file="src/demo.py",
            explicit_paths=("src/demo.py",),
            session_id="session-stale",
        )

        self.assertTrue(selection.freshness_warnings)
        warning = next(item for item in selection.freshness_warnings if item.path == "src/demo.py")
        self.assertEqual("stale", warning.status)
        self.assertIn("changed on disk", warning.reason)
        self.assertIn("FRESHNESS WARNINGS", assembled.block)
        self.assertIn("src/demo.py", assembled.block)
        self.assertIn("freshness=stale", assembled.block)

    def test_retrieval_warns_when_staged_state_diverges_from_disk(self):
        file_path = self._write_project_file(
            "src/staged_demo.py",
            "def staged_demo():\n    return 'disk'\n",
        )
        history = [
            self._user_message("msg_user_1", "Read src/staged_demo.py and remember it.", turn_id=1),
            self._assistant_read_message(
                message_id="msg_ai_read",
                turn_id=2,
                primary_path="src/staged_demo.py",
                file_content=file_path.read_text(encoding="utf-8"),
            ),
        ]
        self._write_chat("default.json", history)
        self._rebuild("default.json")

        session_id = "session-staged"
        staging = get_staging_area(session_id=session_id, project_root=self.project_root)
        with redirect_stdout(io.StringIO()):
            ok, message = staging.stage(
                StagedFileChange(
                    filepath="src/staged_demo.py",
                    absolute_path=str(file_path),
                    original_content=file_path.read_text(encoding="utf-8"),
                    staged_content="def staged_demo():\n    return 'staged'\n",
                    change_type="modify",
                    status=ChangeStatus.PENDING,
                    session_id=session_id,
                    tool_call_id="call_stage_demo",
                    tool_name="write_file",
                    diff_data=None,
                    stats={"additions": 1, "deletions": 1},
                    created_at="2026-03-08T00:00:03",
                )
            )
        self.assertTrue(ok, message)

        selection, assembled = self._retrieve(
            prompt="What should I trust for src/staged_demo.py?",
            active_file="src/staged_demo.py",
            explicit_paths=("src/staged_demo.py",),
            session_id=session_id,
        )

        self.assertTrue(selection.freshness_warnings)
        warning = next(item for item in selection.freshness_warnings if item.path == "src/staged_demo.py")
        self.assertEqual("staged_divergent", warning.status)
        self.assertIn("pending staged changes", warning.reason)
        self.assertIn("FRESHNESS WARNINGS", assembled.block)
        self.assertIn("src/staged_demo.py", assembled.block)
        self.assertIn("staged_divergent", assembled.block)

    def test_missing_file_warns_and_suppresses_stale_read_recall(self):
        file_path = self._write_project_file(
            "src/missing_demo.py",
            "def missing_demo():\n    return 'before'\n",
        )
        history = [
            self._user_message("msg_user_1", "Read src/missing_demo.py and remember it.", turn_id=1),
            self._assistant_read_message(
                message_id="msg_ai_read",
                turn_id=2,
                primary_path="src/missing_demo.py",
                file_content=file_path.read_text(encoding="utf-8"),
            ),
        ]
        self._write_chat("default.json", history)
        self._rebuild("default.json")
        file_path.unlink()

        selection, assembled = self._retrieve(
            prompt="What is in src/missing_demo.py now?",
            active_file="src/missing_demo.py",
            explicit_paths=("src/missing_demo.py",),
            session_id="session-missing",
        )

        warning = next(item for item in selection.freshness_warnings if item.path == "src/missing_demo.py")
        self.assertEqual("missing", warning.status)
        self.assertIn("missing now", warning.reason)
        self.assertFalse(any(hit.entry.primary_path == "src/missing_demo.py" for hit in selection.positive_hits))
        self.assertIn("freshness=missing", assembled.block)

    def test_unrelated_stale_file_does_not_warn_current_target(self):
        stale_path = self._write_project_file(
            "src/unrelated.py",
            "def unrelated():\n    return 'before'\n",
        )
        live_path = self._write_project_file(
            "src/live.py",
            "def live():\n    return 'current'\n",
        )
        history = [
            self._user_message("msg_user_1", "Read both files.", turn_id=1),
            self._assistant_read_message(
                message_id="msg_ai_unrelated",
                turn_id=2,
                primary_path="src/unrelated.py",
                file_content=stale_path.read_text(encoding="utf-8"),
            ),
            self._assistant_read_message(
                message_id="msg_ai_live",
                turn_id=3,
                primary_path="src/live.py",
                file_content=live_path.read_text(encoding="utf-8"),
            ),
        ]
        self._write_chat("default.json", history)
        self._rebuild("default.json")
        stale_path.write_text("def unrelated():\n    return 'after'\n", encoding="utf-8")

        selection, assembled = self._retrieve(
            prompt="What is in src/live.py now?",
            active_file="src/live.py",
            explicit_paths=("src/live.py",),
            session_id="session-unrelated",
        )

        self.assertFalse(any(item.path == "src/unrelated.py" for item in selection.freshness_warnings))
        self.assertNotIn("src/unrelated.py", assembled.block)

    def test_active_file_stale_warning_outranks_weak_same_path_recall(self):
        file_path = self._write_project_file(
            "src/demo.py",
            "def demo():\n    return 'before'\n",
        )
        history = [
            self._user_message("msg_user_1", "Inspect src/demo.py.", turn_id=1),
            self._assistant_read_message(
                message_id="msg_ai_read",
                turn_id=2,
                primary_path="src/demo.py",
                file_content=file_path.read_text(encoding="utf-8"),
            ),
            self._assistant_search_message(
                message_id="msg_ai_search",
                turn_id=3,
                primary_path="src/demo.py",
            ),
        ]
        self._write_chat("default.json", history)
        self._rebuild("default.json")
        file_path.write_text("def demo():\n    return 'after'\n", encoding="utf-8")

        selection, assembled = self._retrieve(
            prompt="What is in src/demo.py now?",
            active_file="src/demo.py",
            explicit_paths=("src/demo.py",),
            session_id="session-weak-recall",
        )

        self.assertTrue(selection.freshness_warnings)
        self.assertTrue(selection.positive_hits)
        self.assertFalse(any((hit.entry.summary or "").startswith("📖 read_file(") for hit in selection.positive_hits))
        self.assertTrue(any("grep_search" in (hit.entry.summary or "") for hit in selection.positive_hits))
        self.assertLess(assembled.block.index("FRESHNESS WARNINGS"), assembled.block.index("RELEVANT HISTORY"))

    def _retrieve(
        self,
        *,
        prompt: str,
        active_file: str,
        explicit_paths: tuple[str, ...],
        session_id: str,
    ):
        query = build_recall_query(
            prompt=prompt,
            active_file=active_file,
            explicit_file_targets=explicit_paths,
            last_tool_result=None,
        )
        selection = retrieve_relevant_context(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            model_name="gpt-4o",
            query=query,
            visible_turn_ids=(),
            history_tokens=2200,
            chats_dir=str(self.chats_dir),
            session_id=session_id,
        )
        assembled = assemble_retrieved_context_block(selection=selection, model_name="gpt-4o")
        return selection, assembled

    def _rebuild(self, chat_file: str):
        rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file=chat_file,
            chats_dir=str(self.chats_dir),
        )

    def _assistant_read_message(
        self,
        *,
        message_id: str,
        turn_id: int,
        primary_path: str,
        file_content: str,
    ):
        return self._assistant_tool_message(
            message_id=message_id,
            turn_id=turn_id,
            tool_name="read_file",
            content=file_content,
            summary=f"📖 read_file({primary_path})",
            retrieval_text=f"Read {primary_path} (full file). Revalidate before acting because read results can go stale.",
            primary_path=primary_path,
            summary_struct={
                "tool_name": "read_file",
                "op": "read",
                "status": "success",
                "success": True,
                "intent": "file_read",
                "primary_path": primary_path,
                "paths": [primary_path],
                "freshness": "revalidate_before_acting",
                "signal_tags": ["read_file", Path(primary_path).name],
                "symbol_hints": [Path(primary_path).stem],
            },
        )

    def _assistant_search_message(self, *, message_id: str, turn_id: int, primary_path: str):
        return self._assistant_tool_message(
            message_id=message_id,
            turn_id=turn_id,
            tool_name="grep_search",
            content=f"Found demo symbol in {primary_path}.",
            summary=f"🔎 grep_search({primary_path})",
            retrieval_text=f"Searched {primary_path} for demo-related code.",
            primary_path=primary_path,
            summary_struct={
                "tool_name": "grep_search",
                "op": "search",
                "status": "success",
                "success": True,
                "intent": "generic_tool",
                "primary_path": primary_path,
                "paths": [primary_path],
                "freshness": "stable_session_fact",
                "signal_tags": ["search", "demo", Path(primary_path).name],
                "symbol_hints": ["demo"],
            },
        )

    def _assistant_tool_message(
        self,
        *,
        message_id: str,
        turn_id: int,
        tool_name: str,
        content: str,
        summary: str,
        retrieval_text: str,
        primary_path: str,
        summary_struct: dict,
    ):
        return {
            "id": message_id,
            "role": "assistant",
            "author": "Cascade",
            "agent_id": "cascade",
            "timestamp": f"2026-03-08T00:00:0{turn_id}",
            "turn_id": turn_id,
            "content": [
                {"type": "text", "text": f"I used {tool_name} on {primary_path}."},
                {
                    "type": "tool_result",
                    "tool_use_id": f"call_{message_id}",
                    "content": content,
                    "summary": summary,
                    "retrieval_text": retrieval_text,
                    "importance": "medium",
                    "is_error": False,
                    "summary_struct": summary_struct,
                },
            ],
        }

    def _user_message(self, message_id: str, text: str, turn_id: int):
        return {
            "id": message_id,
            "sender": "User",
            "message": text,
            "timestamp": f"2026-03-08T00:00:0{turn_id}",
            "target": "cascade",
            "turn_id": turn_id,
        }

    def _write_chat(self, chat_file: str, history):
        path = self.chats_dir / chat_file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(history, indent=2), encoding="utf-8")
        return path

    def _write_project_file(self, relative_path: str, content: str) -> Path:
        path = self.project_root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path


if __name__ == "__main__":
    unittest.main()
