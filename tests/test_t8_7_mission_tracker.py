from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from server.engine.context_engine.assembler import assemble_retrieved_context_block
from server.engine.context_engine.entry_builders import build_entries_for_message
from server.engine.context_engine.mission_queries import select_active_mission_snapshot
from server.engine.context_engine.mission_tracker import derive_mission_records_from_entry
from server.engine.context_engine.mutation_store import append_mutation_tombstone
from server.engine.context_engine.mutation_tombstones import build_revert_branch_tombstone
from server.engine.context_engine.rebuild import rebuild_chat_index
from server.engine.context_engine.retrieval import build_recall_query, retrieve_relevant_context
from server.engine.context_engine.storage_paths import compute_workspace_id


class TestT87MissionTracker(unittest.TestCase):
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
        self.workspace_id = compute_workspace_id(str(self.project_root), None)

    def test_intent_extraction_classifies_primary_and_blocker_turns(self):
        primary_records = self._records_from_user_turn(
            message_id="msg_user_primary",
            turn_id=1,
            text="Implement user authentication across the app.",
        )
        self.assertEqual(1, len(primary_records))
        self.assertEqual("primary", primary_records[0].goal_type)
        self.assertEqual("active", primary_records[0].status)
        self.assertEqual("primary_start", primary_records[0].event_kind)
        self.assertIn("authentication", primary_records[0].title.lower())

        blocker_records = self._records_from_user_turn(
            message_id="msg_user_blocker",
            turn_id=2,
            text="Before that, first fix the failing login redirect bug blocking the auth flow.",
        )
        self.assertEqual(1, len(blocker_records))
        self.assertEqual("blocker", blocker_records[0].goal_type)
        self.assertEqual("active", blocker_records[0].status)
        self.assertEqual("blocker_start", blocker_records[0].event_kind)
        self.assertIn("login redirect bug", blocker_records[0].title.lower())

    def test_blocker_resolution_prompts_return_to_primary_mission(self):
        history = [
            self._user_message("msg_user_1", 1, "Implement user authentication across the app."),
            self._user_message("msg_user_2", 2, "Before that, first fix the failing login redirect bug blocking the auth flow."),
            self._user_message("msg_user_3", 3, "That redirect bug is fixed now."),
        ]
        self._write_chat("default.json", history)
        self._rebuild("default.json")

        query = build_recall_query(prompt="What should we do next?", active_file="server/routes/auth.py")
        snapshot = select_active_mission_snapshot(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            query=query,
            project_id=None,
        )
        self.assertIsNotNone(snapshot)
        self.assertIn("authentication", snapshot.primary_title.lower())
        self.assertTrue(snapshot.should_prompt_return)
        self.assertTrue(any("redirect bug" in item.lower() for item in snapshot.recent_completed_titles))

        selection = retrieve_relevant_context(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            model_name="gpt-4o",
            query=query,
            visible_turn_ids=(),
            history_tokens=1800,
            chats_dir=str(self.chats_dir),
        )
        assembled = assemble_retrieved_context_block(selection=selection, model_name="gpt-4o")
        self.assertIn("ACTIVE MISSION", assembled.block)
        self.assertIn("Primary mission: Implement user authentication across the app", assembled.block)
        self.assertIn("consider returning to the primary mission", assembled.block.lower())

    def test_supersession_replaces_old_primary_without_gaslighting(self):
        history = [
            self._user_message("msg_user_1", 1, "Implement user authentication across the app."),
            self._user_message("msg_user_2", 2, "Before that, first fix the failing login redirect bug blocking the auth flow."),
            self._user_message("msg_user_3", 3, "That redirect bug is fixed now."),
            self._user_message("msg_user_4", 4, "Forget authentication. The new priority is building the mobile remote controller first."),
        ]
        self._write_chat("superseded.json", history)
        self._rebuild("superseded.json")

        query = build_recall_query(prompt="What should we do next on the new priority?", active_file="js/mobile_remote.js")
        snapshot = select_active_mission_snapshot(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="superseded.json",
            query=query,
            project_id=None,
        )
        self.assertIsNotNone(snapshot)
        self.assertIn("mobile remote controller", snapshot.primary_title.lower())
        self.assertFalse(snapshot.should_prompt_return)

        selection = retrieve_relevant_context(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="superseded.json",
            model_name="gpt-4o",
            query=query,
            visible_turn_ids=(),
            history_tokens=1800,
            chats_dir=str(self.chats_dir),
        )
        assembled = assemble_retrieved_context_block(selection=selection, model_name="gpt-4o")
        self.assertIn("ACTIVE MISSION", assembled.block)
        self.assertIn("mobile remote controller", assembled.block.lower())
        self.assertNotIn("consider returning to the primary mission", assembled.block.lower())

    def test_reverted_detour_is_removed_from_active_snapshot(self):
        history = [
            self._user_message("msg_user_1", 1, "Implement user authentication across the app."),
            self._user_message("msg_user_2", 2, "Before that, first fix the revert regression in chat mutation flow."),
        ]
        self._write_chat("reverted.json", history)
        tombstone = build_revert_branch_tombstone(
            workspace_id=self.workspace_id,
            chat_file="reverted.json",
            trigger_message_id="msg_user_revert",
            trigger_turn_id=3,
            dead_messages=[history[1]],
            prior_summary="The revert-regression detour was rolled back.",
        )
        append_mutation_tombstone(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="reverted.json",
            tombstone=tombstone,
        )
        self._rebuild("reverted.json")

        query = build_recall_query(prompt="What should we continue now?", active_file="server/routes/auth.py")
        snapshot = select_active_mission_snapshot(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="reverted.json",
            query=query,
            project_id=None,
        )
        self.assertIsNotNone(snapshot)
        self.assertIn("authentication", snapshot.primary_title.lower())
        self.assertFalse(snapshot.active_detour_title)
        self.assertFalse(snapshot.blocker_titles)

        selection = retrieve_relevant_context(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="reverted.json",
            model_name="gpt-4o",
            query=query,
            visible_turn_ids=(),
            history_tokens=1800,
            chats_dir=str(self.chats_dir),
        )
        assembled = assemble_retrieved_context_block(selection=selection, model_name="gpt-4o")
        self.assertIn("Primary mission: Implement user authentication across the app", assembled.block)
        self.assertNotIn("revert regression", assembled.block.lower())

    def _records_from_user_turn(self, *, message_id: str, turn_id: int, text: str):
        entries = build_entries_for_message(
            workspace_id=self.workspace_id,
            chat_file="default.json",
            message=self._user_message(message_id, turn_id, text),
            effective_turn_id=turn_id,
        )
        user_entry = next(entry for entry in entries if entry.kind == "user_request")
        return derive_mission_records_from_entry(user_entry)

    def _user_message(self, message_id: str, turn_id: int, text: str):
        return {
            "id": message_id,
            "sender": "User",
            "message": text,
            "timestamp": f"2026-03-08T00:00:{turn_id:02d}",
            "target": "cascade",
            "turn_id": turn_id,
        }

    def _write_chat(self, chat_file: str, history):
        path = self.chats_dir / chat_file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(history, indent=2), encoding="utf-8")
        return path

    def _rebuild(self, chat_file: str):
        return rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file=chat_file,
            chats_dir=str(self.chats_dir),
        )


if __name__ == "__main__":
    unittest.main()
