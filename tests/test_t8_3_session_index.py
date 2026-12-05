from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from server.engine.context_engine.index_store import fetch_entries
from server.engine.context_engine.mutation_store import append_mutation_tombstone, load_chat_context_state
from server.engine.context_engine.mutation_tombstones import (
    build_rejected_staged_change_tombstone,
    build_revert_branch_tombstone,
)
from server.engine.context_engine.rebuild import rebuild_chat_index
from server.engine.context_engine.search_runtime import (
    index_saved_assistant_message,
    search_chat_index_results,
)
from server.engine.context_engine.storage_paths import compute_workspace_id


class TestT83SessionIndex(unittest.TestCase):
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
        self.workspace_id = compute_workspace_id(str(self.project_root))

    def test_append_mutation_tombstone_mirrors_to_sqlite_and_metadata(self):
        self._write_chat(
            "default.json",
            [self._user_message("msg_user_1", "Reject this staged change.", turn_id=1)],
        )
        tombstone = build_rejected_staged_change_tombstone(
            workspace_id=self.workspace_id,
            chat_file="default.json",
            filepath="server/engine/routes.py",
            call_id="call_reject_1",
            trigger_message_id="msg_user_1",
            trigger_turn_id=1,
            prior_summary="Rejected a staged modification to routes.py.",
        )

        result = append_mutation_tombstone(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            tombstone=tombstone,
            message_revision_hash="sha256:test-reject",
        )

        self.assertTrue(result.persisted_to_metadata)
        self.assertTrue(result.persisted_to_sqlite)
        self.assertTrue(result.sqlite_entry_ids)

        state = load_chat_context_state(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
        )
        self.assertEqual(1, len(state["mutation_tombstones"]))
        self.assertEqual(tombstone.tombstone_id, state["mutation_tombstones"][0].tombstone_id)

        rows = fetch_entries(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            kind="rejected_staged_tombstone",
            include_blocked=True,
        )
        self.assertEqual(1, len(rows))
        self.assertEqual("server/engine/routes.py", rows[0].primary_path)

    def test_rebuild_chat_index_rehydrates_chat_json_and_fallback_tombstones(self):
        assistant = self._assistant_message(
            summary="Pytest failed for stale row rebuild coverage",
            retrieval_text="Pytest showed stale row rebuild coverage was missing for the session index.",
            note_text="I traced the rebuild contract to chat JSON plus fallback tombstones.",
        )
        history = [
            self._user_message("msg_user_1", "Investigate stale row rebuild coverage.", turn_id=1),
            assistant,
        ]
        self._write_chat("default.json", history)
        tombstone = build_revert_branch_tombstone(
            workspace_id=self.workspace_id,
            chat_file="default.json",
            trigger_message_id="msg_user_1",
            trigger_turn_id=1,
            dead_messages=[assistant],
            prior_summary="Reverted the stale-row rebuild investigation branch.",
        )
        append_mutation_tombstone(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            tombstone=tombstone,
            message_revision_hash="sha256:rebuild",
        )

        result = rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            chats_dir=str(self.chats_dir),
        )

        self.assertEqual(2, result.message_count)
        self.assertEqual(3, result.message_entry_count)
        self.assertEqual(1, result.tombstone_entry_count)

        rows = fetch_entries(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            include_blocked=True,
        )
        self.assertEqual(
            {"assistant_note", "failure_outcome", "revert_outcome", "revert_tombstone", "tool_recall", "user_request"},
            {row.kind for row in rows},
        )

    def test_live_assistant_upsert_replaces_stale_rows_for_same_message_id(self):
        user = self._user_message("msg_user_1", "Fix duplicate session-index rows.", turn_id=1)
        original = self._assistant_message(
            summary="Original duplicate-row summary",
            retrieval_text="The initial assistant save still produced duplicate stale rows.",
            note_text="I found duplicate stale rows after the first assistant save.",
        )
        updated = self._assistant_message(
            summary="Updated duplicate-row summary",
            retrieval_text="The final assistant save now replaces stale rows for the same message id.",
            note_text="I tightened the assistant save path so stale rows are replaced.",
        )

        self._write_chat("default.json", [user, original])
        index_saved_assistant_message(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            message=original,
            chats_dir=str(self.chats_dir),
        )

        self._write_chat("default.json", [user, updated])
        index_saved_assistant_message(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            message=updated,
            chats_dir=str(self.chats_dir),
        )

        rows = fetch_entries(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            message_id="msg_ai_1",
            include_blocked=True,
        )
        tool_recall_rows = [row for row in rows if row.kind == "tool_recall"]
        assistant_rows = [row for row in rows if row.kind == "assistant_note"]

        self.assertEqual(1, len(tool_recall_rows))
        self.assertEqual(1, len(assistant_rows))
        self.assertEqual("Updated duplicate-row summary", tool_recall_rows[0].summary)
        self.assertNotIn("Original duplicate-row summary", {row.summary for row in rows})

    def test_search_chat_index_results_returns_filtered_snippets(self):
        default_history = [
            self._user_message("msg_user_1", "Investigate stale rows in the session index.", turn_id=1),
            self._assistant_message(
                summary="Default chat stale-row hit",
                retrieval_text="The stale rows are produced during assistant upsert replacement.",
                note_text="Default chat note about stale row replacement.",
            ),
        ]
        alt_history = [
            self._user_message("msg_user_alt", "Investigate workspace migration.", turn_id=1),
            self._assistant_message(
                message_id="msg_ai_alt",
                summary="Alt chat workspace migration hit",
                retrieval_text="The workspace migration search should only hit the alternate chat.",
                note_text="Alternate chat note about workspace migration.",
            ),
        ]
        self._write_chat("default.json", default_history)
        self._write_chat("alt.json", alt_history)

        rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            chats_dir=str(self.chats_dir),
        )
        rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="alt.json",
            chats_dir=str(self.chats_dir),
        )

        filtered = search_chat_index_results(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            query="stale rows",
            chat_file="default.json",
            limit=5,
            chats_dir=str(self.chats_dir),
        )
        self.assertTrue(filtered)
        self.assertTrue(all(item["chat_file"] == "default.json" for item in filtered))
        self.assertTrue(any("stale rows" in item["snippet"].lower() for item in filtered))

        workspace_hits = search_chat_index_results(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            query="workspace migration",
            limit=5,
            chats_dir=str(self.chats_dir),
        )
        self.assertTrue(workspace_hits)
        self.assertEqual("alt.json", workspace_hits[0]["chat_file"])
        self.assertGreaterEqual(workspace_hits[0]["match_length"], len("workspace migration"))

    def _assistant_message(
        self,
        summary: str,
        retrieval_text: str,
        note_text: str,
        message_id: str = "msg_ai_1",
    ):
        return {
            "id": message_id,
            "role": "assistant",
            "author": "Cascade",
            "agent_id": "cascade",
            "timestamp": "2026-03-08T00:00:01",
            "turn_id": 1,
            "content": [
                {"type": "text", "text": note_text},
                {
                    "type": "tool_result",
                    "tool_use_id": "call_pytest_t8_3",
                    "content": "FAILED tests/test_t8_3_session_index.py::test_live_assistant_upsert_replaces_stale_rows_for_same_message_id",
                    "is_error": True,
                    "summary": summary,
                    "retrieval_text": retrieval_text,
                    "importance": "critical",
                    "summary_struct": {
                        "primary_path": "tests/test_t8_3_session_index.py",
                        "paths": ["tests/test_t8_3_session_index.py"],
                        "signal_tags": ["pytest", "session-index", "upsert"],
                        "symbol_hints": ["test_live_assistant_upsert_replaces_stale_rows_for_same_message_id"],
                        "freshness": "stable_session_fact",
                        "status": "error",
                    },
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


if __name__ == "__main__":
    unittest.main()
