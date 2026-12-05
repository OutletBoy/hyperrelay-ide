from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Iterable, List, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from server.engine.context_engine.assembler import assemble_retrieved_context_block
from server.engine.context_engine.impact_graph import build_impact_report
from server.engine.context_engine.mutation_tombstones import build_legacy_diff_revert_tombstone
from server.engine.context_engine.proof_ledger import extract_proof_claims
from server.engine.context_engine.proof_queries import build_verification_state
from server.engine.context_engine.rebuild import rebuild_chat_index
from server.engine.context_engine.reporting import build_retrieval_report_payload
from server.engine.context_engine.retrieval import build_recall_query, retrieve_relevant_context
from server.engine.context_engine.search_runtime import mirror_mutation_tombstone


class TestT89ProofLedger(unittest.TestCase):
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

    def test_claim_extraction_marks_fix_language_as_assumed_work(self):
        claims = extract_proof_claims(
            "I fixed `server/engine/service.py` and this should work now.",
            primary_path="server/engine/service.py",
            paths=("server/engine/service.py",),
            symbols=("handle_request",),
        )

        self.assertEqual(1, len(claims))
        self.assertIn("server/engine/service.py", claims[0].paths)
        self.assertIn("handle_request", claims[0].symbols)
        self.assertEqual("assumed", claims[0].status)

    def test_verification_state_transitions_unverified_verified_invalidated(self):
        self._write_source(
            "server/engine/service.py",
            """
            def handle_request(payload):
                return {"ok": True, "payload": payload}
            """,
        )
        self._write_source(
            "tests/test_service.py",
            """
            from server.engine.service import handle_request

            def test_handle_request():
                assert handle_request({"x": 1})["ok"] is True
            """,
        )
        self._write_chat(
            "default.json",
            [
                self._user_message(
                    "msg_user_1",
                    1,
                    "Fix handle_request in server/engine/service.py and make sure it is verified.",
                ),
                self._assistant_message(
                    "msg_assistant_1",
                    1,
                    "I fixed `server/engine/service.py`; this should solve it.",
                    tool_results=[self._patch_result_part("call_patch_1", "server/engine/service.py")],
                ),
            ],
        )
        rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            chats_dir=str(self.chats_dir),
        )

        query = self._query()
        impact_report = build_impact_report(project_root=str(self.project_root), query=query)
        state_before = build_verification_state(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            query=query,
            impact_report=impact_report,
        )

        self.assertIsNotNone(state_before)
        self.assertFalse(state_before.verified_records)
        self.assertTrue(any(gap.gap_kind == "assumed_unverified" for gap in state_before.gaps))

        self._append_messages(
            "default.json",
            [
                self._assistant_message(
                    "msg_assistant_2",
                    2,
                    "I ran targeted pytest validation for the service change.",
                    tool_results=[
                        self._terminal_result_part(
                            "call_terminal_1",
                            "py -m pytest tests/test_service.py -v",
                            output="============================== 1 passed in 0.04s ==============================",
                        )
                    ],
                )
            ],
        )
        rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            chats_dir=str(self.chats_dir),
        )

        state_verified = build_verification_state(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            query=query,
            impact_report=impact_report,
        )

        self.assertTrue(state_verified.verified_records)
        self.assertTrue(any(record.status == "valid" for record in state_verified.verified_records))
        self.assertFalse(any(gap.gap_kind == "assumed_unverified" for gap in state_verified.gaps))

        self._write_source(
            "server/engine/service.py",
            """
            def handle_request(payload):
                return {"ok": True, "payload": payload, "changed": True}
            """,
        )
        self._append_messages(
            "default.json",
            [
                self._assistant_message(
                    "msg_assistant_3",
                    3,
                    "I adjusted `server/engine/service.py` again after the earlier test run.",
                    tool_results=[self._patch_result_part("call_patch_2", "server/engine/service.py")],
                )
            ],
        )
        rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            chats_dir=str(self.chats_dir),
        )

        state_invalidated = build_verification_state(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            query=query,
            impact_report=impact_report,
        )

        self.assertTrue(state_invalidated.invalidated_records)
        self.assertTrue(any(record.status == "invalidated" for record in state_invalidated.invalidated_records))
        self.assertTrue(any(gap.gap_kind in {"stale_proof", "assumed_unverified"} for gap in state_invalidated.gaps))

    def test_tombstone_invalidates_verified_status(self):
        self._write_source(
            "server/engine/service.py",
            """
            def handle_request(payload):
                return {"ok": True, "payload": payload}
            """,
        )
        self._write_source(
            "tests/test_service.py",
            """
            from server.engine.service import handle_request

            def test_handle_request():
                assert handle_request({"x": 1})["ok"] is True
            """,
        )
        self._write_chat(
            "default.json",
            [
                self._user_message("msg_user_1", 1, "Fix handle_request in server/engine/service.py."),
                self._assistant_message(
                    "msg_assistant_1",
                    1,
                    "I fixed `server/engine/service.py`.",
                    tool_results=[self._patch_result_part("call_patch_1", "server/engine/service.py")],
                ),
                self._assistant_message(
                    "msg_assistant_2",
                    2,
                    "I ran targeted tests for the service.",
                    tool_results=[
                        self._terminal_result_part(
                            "call_terminal_1",
                            "py -m pytest tests/test_service.py -v",
                            output="============================== 1 passed in 0.03s ==============================",
                        )
                    ],
                ),
            ],
        )
        rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            chats_dir=str(self.chats_dir),
        )

        tombstone = build_legacy_diff_revert_tombstone(
            workspace_id="workspace:test",
            chat_file="default.json",
            trigger_message_id="msg_assistant_3",
            file_path="server/engine/service.py",
            trigger_turn_id=3,
            prior_summary="Reverted the validated service patch.",
        )
        mirror_mutation_tombstone(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            tombstone=tombstone,
        )

        query = self._query()
        impact_report = build_impact_report(project_root=str(self.project_root), query=query)
        state = build_verification_state(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            query=query,
            impact_report=impact_report,
        )

        self.assertTrue(state.invalidated_records)
        self.assertTrue(any(record.invalidated_by.startswith("tombstone:") for record in state.invalidated_records))

    def test_retrieval_assembler_renders_verification_state(self):
        self._write_source(
            "server/engine/service.py",
            """
            def handle_request(payload):
                return {"ok": True, "payload": payload}
            """,
        )
        self._write_source(
            "server/routes/api.py",
            """
            from server.engine.service import handle_request

            def post_send(payload):
                return handle_request(payload)
            """,
        )
        self._write_source(
            "tests/test_service.py",
            """
            from server.engine.service import handle_request

            def test_handle_request():
                assert handle_request({"x": 1})["ok"] is True
            """,
        )
        self._write_chat(
            "default.json",
            [
                self._user_message("msg_user_1", 1, "Fix handle_request in server/engine/service.py."),
                self._assistant_message(
                    "msg_assistant_1",
                    1,
                    "I fixed `server/engine/service.py`, but this is not proven yet.",
                    tool_results=[self._patch_result_part("call_patch_1", "server/engine/service.py")],
                ),
            ],
        )
        rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            chats_dir=str(self.chats_dir),
        )

        query = build_recall_query(
            prompt="Is handle_request in server/engine/service.py fixed and verified?",
            active_file="server/engine/service.py",
            explicit_file_targets=("server/engine/service.py",),
            working_set_paths=(
                "server/engine/service.py",
                "server/routes/api.py",
                "tests/test_service.py",
            ),
        )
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
        report = build_retrieval_report_payload(selection, assembled)

        self.assertIn("VERIFICATION STATE", assembled.block)
        self.assertIn("Assumed / Unverified", assembled.block)
        self.assertIsNotNone(report.get("verification_state"))

    def _query(self):
        return build_recall_query(
            prompt="Is handle_request in server/engine/service.py fixed and verified? What else is still unverified?",
            active_file="server/engine/service.py",
            explicit_file_targets=("server/engine/service.py",),
            working_set_paths=(
                "server/engine/service.py",
                "tests/test_service.py",
            ),
        )

    def _write_source(self, relative_path: str, content: str):
        path = self.project_root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self._trim(content), encoding="utf-8")
        return path

    def _write_chat(self, chat_file: str, history: Sequence[dict]):
        path = self.chats_dir / chat_file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(list(history), indent=2), encoding="utf-8")
        return path

    def _append_messages(self, chat_file: str, messages: Iterable[dict]):
        path = self.chats_dir / chat_file
        history = json.loads(path.read_text(encoding="utf-8"))
        history.extend(list(messages))
        path.write_text(json.dumps(history, indent=2), encoding="utf-8")
        return path

    def _user_message(self, message_id: str, turn_id: int, text: str):
        return {
            "id": message_id,
            "sender": "User",
            "message": text,
            "timestamp": f"2026-03-08T00:00:{turn_id:02d}",
            "target": "cascade",
            "turn_id": turn_id,
        }

    def _assistant_message(self, message_id: str, turn_id: int, text: str, tool_results: Sequence[dict] = ()): 
        content: List[dict] = []
        if text:
            content.append({"type": "text", "text": text})
        content.extend(tool_results)
        return {
            "id": message_id,
            "sender": "assistant",
            "author": "cascade",
            "agent_id": "cascade",
            "timestamp": f"2026-03-08T00:10:{turn_id:02d}",
            "turn_id": turn_id,
            "content": content,
        }

    def _patch_result_part(self, call_id: str, relative_path: str):
        path = self.project_root / relative_path
        stat = path.stat()
        content = path.read_text(encoding="utf-8")
        return {
            "type": "tool_result",
            "tool_use_id": call_id,
            "summary": f"✅ patch_file({relative_path})",
            "retrieval_text": f"Patched {relative_path}. This remains valid until the file changes again.",
            "importance": "high",
            "is_error": False,
            "content": content,
            "summary_struct": {
                "tool_name": "patch_file",
                "op": "patch",
                "status": "success",
                "success": True,
                "intent": "code_modification",
                "primary_path": relative_path,
                "paths": [relative_path],
                "freshness": "stable_until_file_changes",
                "signal_tags": ["patch", Path(relative_path).name, "service", "handle_request"],
                "symbol_hints": ["handle_request"],
                "call_id": call_id,
                "observed_hash": self._hash_text(content),
                "observed_mtime_ns": stat.st_mtime_ns,
                "observed_size": len(content.encode("utf-8")),
                "observed_source": "disk",
            },
        }

    def _terminal_result_part(self, call_id: str, command: str, output: str):
        return {
            "type": "tool_result",
            "tool_use_id": call_id,
            "summary": f"✅ run_terminal(test) — {command}",
            "retrieval_text": "Ran terminal command (test). Key output: 1 passed.",
            "importance": "high",
            "is_error": False,
            "content": output,
            "summary_struct": {
                "tool_name": "run_terminal",
                "op": "terminal",
                "status": "success",
                "success": True,
                "intent": "terminal_execution",
                "primary_path": "",
                "paths": [],
                "freshness": "stable_session_fact",
                "signal_tags": ["pytest", "test", "tests", "test_service", "passed"],
                "command_type": "test",
                "command_preview": command,
                "highlights": ["1 passed"],
                "call_id": call_id,
            },
        }

    def _hash_text(self, text: str) -> str:
        import hashlib

        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _trim(self, text: str) -> str:
        return "\n".join(line.rstrip() for line in text.strip().splitlines()) + "\n"
