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
from server.engine.context_engine.impact_graph import build_impact_report
from server.engine.context_engine.rebuild import rebuild_chat_index
from server.engine.context_engine.reporting import build_retrieval_report_payload
from server.engine.context_engine.retrieval import build_recall_query, retrieve_relevant_context


class TestT88ImpactGraph(unittest.TestCase):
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

    def test_symbol_consumers_and_tests_are_reported(self):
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

        query = build_recall_query(
            prompt="Refactor handle_request in server/engine/service.py and tell me what else to verify.",
            active_file="server/engine/service.py",
            explicit_file_targets=("server/engine/service.py",),
            working_set_paths=(
                "server/engine/service.py",
                "server/routes/api.py",
                "tests/test_service.py",
            ),
        )
        report = build_impact_report(project_root=str(self.project_root), query=query)

        self.assertIsNotNone(report)
        self.assertEqual("server/engine/service.py", report.anchor_path)
        self.assertEqual("handle_request", report.anchor_symbol)
        self.assertIn("server/routes/api.py", report.impacted_files)
        self.assertIn("tests/test_service.py", report.impacted_tests)
        self.assertTrue(any(edge.edge_type in {"imports", "calls", "tests"} for edge in report.top_edges))

    def test_low_signal_change_is_suppressed(self):
        self._write_source(
            "app/helpers.py",
            """
            def local_helper(value):
                return value + 1
            """,
        )

        query = build_recall_query(
            prompt="Update local_helper in app/helpers.py.",
            active_file="app/helpers.py",
            explicit_file_targets=("app/helpers.py",),
            working_set_paths=("app/helpers.py",),
        )
        report = build_impact_report(project_root=str(self.project_root), query=query)

        self.assertIsNone(report)

    def test_retrieval_assembles_impact_analysis_block(self):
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
                self._user_message(
                    "msg_user_1",
                    1,
                    "We need to change handle_request in server/engine/service.py.",
                )
            ],
        )
        rebuild_chat_index(
            project_root=str(self.project_root),
            relay_dir=str(self.relay_dir),
            chat_file="default.json",
            chats_dir=str(self.chats_dir),
        )

        query = build_recall_query(
            prompt="We need to change handle_request in server/engine/service.py. What else should we verify?",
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

        self.assertIn("IMPACT ANALYSIS", assembled.block)
        self.assertIn("handle_request", assembled.block)
        self.assertIn("server/routes/api.py", assembled.block)
        self.assertIn("tests/test_service.py", assembled.block)
        self.assertIsNotNone(report.get("impact_analysis"))

    def _write_source(self, relative_path: str, content: str):
        path = self.project_root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self._trim(content), encoding="utf-8")
        return path

    def _write_chat(self, chat_file: str, history):
        path = self.chats_dir / chat_file
        path.parent.mkdir(parents=True, exist_ok=True)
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

    def _trim(self, text: str) -> str:
        return "\n".join(line.rstrip() for line in text.strip().splitlines()) + "\n"


if __name__ == "__main__":
    unittest.main()
