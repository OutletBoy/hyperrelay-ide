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
from server.engine.context_engine.entry_builders import build_entries_for_message, build_tombstone_entry
from server.engine.context_engine.mutation_store import append_mutation_tombstone
from server.engine.context_engine.mutation_tombstones import build_revert_branch_tombstone
from server.engine.context_engine.outcome_memory import derive_outcome_records_from_entry, synthesize_outcome_entries
from server.engine.context_engine.rebuild import rebuild_chat_index
from server.engine.context_engine.retrieval import build_recall_query, retrieve_relevant_context
from server.engine.context_engine.storage_paths import compute_workspace_id


class TestT85OutcomeMemory(unittest.TestCase):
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

    def test_tombstone_conversion_derives_revert_outcome(self):
        reverted_assistant = self._assistant_message(
            message_id="msg_ai_reverted",
            turn_id=2,
            note_text="I changed the preview guard in server/engine/routes.py.",
            tool_summary="Patched revert preview guard in routes.py",
            retrieval_text="Patched server/engine/routes.py to guard revert preview payload construction.",
            primary_path="server/engine/routes.py",
            signal_tags=["patch", "revert", "preview"],
            symbol_hints=["build_preview"],
            is_error=False,
        )
        tombstone = build_revert_branch_tombstone(
            workspace_id=self.workspace_id,
            chat_file="default.json",
            trigger_message_id="msg_user_1",
            trigger_turn_id=1,
            dead_messages=[reverted_assistant],
            prior_summary="The routes.py revert-preview patch was reverted after it broke targeted tests.",
        )
        tombstone_entry = build_tombstone_entry(
            workspace_id=self.workspace_id,
            chat_file="default.json",
            tombstone=tombstone,
        )

        records = derive_outcome_records_from_entry(tombstone_entry)
        self.assertEqual(1, len(records))
        record = records[0]
        self.assertEqual("revert_outcome", record.outcome_kind)
        self.assertEqual("reverted", record.status)
        self.assertEqual("high", record.negative_prior_strength)
        self.assertIn("server/engine/routes.py", record.paths)

        synthesized = synthesize_outcome_entries(tombstone_entry)
        self.assertEqual(1, len(synthesized))
        self.assertEqual("revert_outcome", synthesized[0].kind)
        self.assertTrue(synthesized[0].negative_prior)
        self.assertIn("guidance", synthesized[0].state)

    def test_test_failure_extraction_produces_structured_negative_prior(self):
        assistant = self._assistant_message(
            message_id="msg_ai_fail",
            turn_id=4,
            note_text="I tried patching retrieval scoring and then ran pytest.",
            tool_summary="Pytest failed after retrieval scoring patch",
            retrieval_text=(
                "FAILED tests/test_context_engine.py::TestOutcomeMemory::test_pytest_failure "
                "- AssertionError: expected revert_outcome guidance"
            ),
            primary_path="server/engine/context_engine/retrieval.py",
            signal_tags=["pytest", "failure", "patch"],
            symbol_hints=["retrieve_relevant_context"],
            is_error=True,
        )
        entries = build_entries_for_message(
            workspace_id=self.workspace_id,
            chat_file="default.json",
            message=assistant,
            effective_turn_id=4,
        )
        tool_entry = next(entry for entry in entries if entry.kind == "tool_recall")

        records = derive_outcome_records_from_entry(tool_entry)
        self.assertEqual(1, len(records))
        record = records[0]
        self.assertEqual("test_failure", record.outcome_kind)
        self.assertEqual("failed", record.status)
        self.assertIn("tests/test_context_engine.py::TestOutcomeMemory::test_pytest_failure", record.summary)
        self.assertIn("retrieve_relevant_context", record.symbols)
        self.assertIn("command:pytest", record.strategy_tags)
        self.assertIn("file:retrieval.py", record.strategy_tags)

    def test_retrieval_formats_outcomes_as_caution_block(self):
        failure_history = [
            self._user_message("msg_user_1", "Fix retrieval outcome guidance.", turn_id=1),
            self._assistant_message(
                message_id="msg_ai_fail",
                turn_id=2,
                note_text="I patched retrieval scoring and ran targeted pytest.",
                tool_summary="Pytest failed after retrieval scoring patch",
                retrieval_text=(
                    "FAILED tests/test_context_engine.py::TestOutcomeMemory::test_pytest_failure "
                    "- AssertionError: expected revert_outcome guidance"
                ),
                primary_path="server/engine/context_engine/retrieval.py",
                signal_tags=["pytest", "failure", "patch"],
                symbol_hints=["retrieve_relevant_context"],
                is_error=True,
            ),
        ]
        self._write_chat("default.json", failure_history)
        rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            chats_dir=str(self.chats_dir),
        )

        query = build_recall_query(
            prompt="Why is retrieve_relevant_context still failing tests in retrieval.py?",
            active_file="server/engine/context_engine/retrieval.py",
            explicit_file_targets=("server/engine/context_engine/retrieval.py",),
            last_tool_result={
                "tool": "run_command",
                "success": False,
                "output": (
                    "FAILED tests/test_context_engine.py::TestOutcomeMemory::test_pytest_failure "
                    "- AssertionError: expected revert_outcome guidance"
                ),
                "error": "AssertionError",
            },
        )
        selection = retrieve_relevant_context(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            model_name="gpt-4o",
            query=query,
            visible_turn_ids=(),
            history_tokens=2400,
            chats_dir=str(self.chats_dir),
        )
        assembled = assemble_retrieved_context_block(selection=selection, model_name="gpt-4o")

        self.assertTrue(any(hit.kind == "failure_outcome" for hit in selection.outcome_hits))
        self.assertFalse(any(hit.kind == "tool_recall" and hit.entry.is_error for hit in selection.positive_hits))
        self.assertIn("PREVIOUS OUTCOMES", assembled.block)
        self.assertIn("- Prior approach:", assembled.block)
        self.assertIn("- Result:", assembled.block)
        self.assertIn("- Guidance:", assembled.block)
        self.assertIn("tests/test_context_engine.py::TestOutcomeMemory::test_pytest_failure", assembled.block)

    def _assistant_message(
        self,
        *,
        message_id: str,
        turn_id: int,
        note_text: str,
        tool_summary: str,
        retrieval_text: str,
        primary_path: str,
        signal_tags: list[str],
        symbol_hints: list[str],
        is_error: bool,
    ):
        return {
            "id": message_id,
            "role": "assistant",
            "author": "Cascade",
            "agent_id": "cascade",
            "timestamp": f"2026-03-08T00:00:0{turn_id}",
            "turn_id": turn_id,
            "content": [
                {"type": "text", "text": note_text},
                {
                    "type": "tool_result",
                    "tool_use_id": f"call_{message_id}",
                    "content": retrieval_text,
                    "summary": tool_summary,
                    "retrieval_text": retrieval_text,
                    "importance": "critical" if is_error else "high",
                    "is_error": is_error,
                    "summary_struct": {
                        "primary_path": primary_path,
                        "paths": [primary_path],
                        "signal_tags": signal_tags,
                        "symbol_hints": symbol_hints,
                        "freshness": "revalidate_before_acting" if is_error else "stable_until_file_changes",
                        "status": "error" if is_error else "ok",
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
