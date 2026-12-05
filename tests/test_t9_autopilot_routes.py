"""
T9.0 Autopilot — API Route Tests
===================================
Verifies:
1. GET /api/autopilot/status returns orchestrator state
2. GET /api/autopilot/queue returns full task list
3. GET /api/autopilot/task/{id} returns single task or 404
4. POST /api/autopilot/queue adds a task (GAP-5)
5. POST /api/autopilot/queue rejects duplicates (409)
6. POST /api/autopilot/merge only merges REVIEW tasks (Invariant D)
7. POST /api/autopilot/reject cleans up branch
8. Dispatch table registration

Run:  py -m pytest tests/test_t9_autopilot_routes.py -v
"""

from __future__ import annotations

import json
import sys
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from server.engine.autopilot.contracts import AutopilotTask, AutopilotConfig, TaskStatus
from server.engine.autopilot.queue import save_queue, load_queue


# ════════════════════════════════════════════════════════════════════════════
# Test Helpers
# ════════════════════════════════════════════════════════════════════════════


def _make_handler(body_dict=None):
    """Create a mock HTTP handler with JSON body."""
    handler = MagicMock()
    handler.wfile = MagicMock()
    if body_dict is not None:
        raw = json.dumps(body_dict).encode("utf-8")
        handler.headers = {"Content-Length": str(len(raw))}
        handler.rfile = BytesIO(raw)
    else:
        handler.headers = {"Content-Length": "0"}
        handler.rfile = BytesIO(b"{}")
    return handler


def _extract_response(handler) -> dict:
    """Extract the JSON response written to handler.wfile."""
    call_args = handler.wfile.write.call_args
    if call_args is None:
        return {}
    raw = call_args[0][0]
    return json.loads(raw.decode("utf-8"))


# ════════════════════════════════════════════════════════════════════════════
# Dispatch Registration
# ════════════════════════════════════════════════════════════════════════════


class TestDispatchRegistration:
    def test_autopilot_in_get_dispatch(self):
        from server.routes import _GET_DISPATCH, autopilot
        entries = [(p, m) for p, m in _GET_DISPATCH if m is autopilot]
        assert len(entries) >= 1

    def test_autopilot_in_post_dispatch(self):
        from server.routes import _POST_DISPATCH, autopilot
        entries = [(p, m) for p, m in _POST_DISPATCH if m is autopilot]
        assert len(entries) >= 1


# ════════════════════════════════════════════════════════════════════════════
# GET /api/autopilot/status
# ════════════════════════════════════════════════════════════════════════════


class TestGetStatus:
    @patch("server.routes.autopilot._get_orchestrator")
    def test_returns_status(self, mock_orch_fn):
        from server.routes.autopilot import _get_status
        mock_orch = MagicMock()
        mock_orch.get_status.return_value = {
            "enabled": False,
            "running": False,
            "queue_size": 3,
        }
        mock_orch_fn.return_value = mock_orch

        handler = _make_handler()
        result = _get_status(handler)
        assert result is True

        resp = _extract_response(handler)
        assert resp["queue_size"] == 3


# ════════════════════════════════════════════════════════════════════════════
# GET /api/autopilot/queue
# ════════════════════════════════════════════════════════════════════════════


class TestGetQueue:
    @patch("server.routes.autopilot._get_queue_path")
    def test_returns_task_list(self, mock_qp, tmp_path):
        from server.routes.autopilot import _get_queue
        qp = str(tmp_path / "queue.json")
        save_queue(qp, [
            AutopilotTask(id="A", title="Task A"),
            AutopilotTask(id="B", title="Task B"),
        ])
        mock_qp.return_value = qp

        handler = _make_handler()
        result = _get_queue(handler)
        assert result is True

        resp = _extract_response(handler)
        assert len(resp) == 2
        assert resp[0]["id"] == "A"


# ════════════════════════════════════════════════════════════════════════════
# GET /api/autopilot/task/{id}
# ════════════════════════════════════════════════════════════════════════════


class TestGetTask:
    @patch("server.routes.autopilot._get_queue_path")
    def test_found(self, mock_qp, tmp_path):
        from server.routes.autopilot import _get_task
        qp = str(tmp_path / "queue.json")
        save_queue(qp, [AutopilotTask(id="T1", title="Fix")])
        mock_qp.return_value = qp

        handler = _make_handler()
        result = _get_task(handler, "T1")
        assert result is True
        resp = _extract_response(handler)
        assert resp["id"] == "T1"

    @patch("server.routes.autopilot._get_queue_path")
    def test_not_found(self, mock_qp, tmp_path):
        from server.routes.autopilot import _get_task
        qp = str(tmp_path / "queue.json")
        save_queue(qp, [])
        mock_qp.return_value = qp

        handler = _make_handler()
        result = _get_task(handler, "NOPE")
        assert result is True
        resp = _extract_response(handler)
        assert resp.get("ok") is False


# ════════════════════════════════════════════════════════════════════════════
# POST /api/autopilot/queue — Add Task
# ════════════════════════════════════════════════════════════════════════════


class TestPostAddTask:
    @patch("server.routes.autopilot._get_queue_path")
    def test_add_task_success(self, mock_qp, tmp_path):
        from server.routes.autopilot import _post_add_task
        qp = str(tmp_path / "queue.json")
        save_queue(qp, [])
        mock_qp.return_value = qp

        handler = _make_handler({"id": "NEW-1", "title": "New task", "scope": "backend"})
        result = _post_add_task(handler)
        assert result is True

        resp = _extract_response(handler)
        assert resp["ok"] is True
        assert resp["task"]["id"] == "NEW-1"

        loaded = load_queue(qp)
        assert len(loaded) == 1

    @patch("server.routes.autopilot._get_queue_path")
    def test_add_duplicate_409(self, mock_qp, tmp_path):
        from server.routes.autopilot import _post_add_task
        qp = str(tmp_path / "queue.json")
        save_queue(qp, [AutopilotTask(id="DUP", title="Exists")])
        mock_qp.return_value = qp

        handler = _make_handler({"id": "DUP", "title": "Duplicate"})
        _post_add_task(handler)

        handler.send_response.assert_called_with(409)

    @patch("server.routes.autopilot._get_queue_path")
    def test_missing_fields_400(self, mock_qp, tmp_path):
        from server.routes.autopilot import _post_add_task
        mock_qp.return_value = str(tmp_path / "queue.json")

        handler = _make_handler({"id": "", "title": ""})
        _post_add_task(handler)
        handler.send_response.assert_called_with(400)


# ════════════════════════════════════════════════════════════════════════════
# POST /api/autopilot/merge — Human Merge Gate
# ════════════════════════════════════════════════════════════════════════════


class TestPostMerge:
    @patch("server.routes.autopilot.merge_task_branch")
    @patch("server.routes.autopilot._get_project_root")
    @patch("server.routes.autopilot._get_queue_path")
    def test_merge_review_task(self, mock_qp, mock_root, mock_merge, tmp_path):
        from server.routes.autopilot import _post_merge
        from server.engine.autopilot.git_safety import GitResult

        qp = str(tmp_path / "queue.json")
        save_queue(qp, [
            AutopilotTask(id="T1", title="Fix", status="review", branch="autopilot/T1"),
        ])
        mock_qp.return_value = qp
        mock_root.return_value = str(tmp_path)
        mock_merge.return_value = GitResult(success=True, message="Merged", sha="abc123")

        handler = _make_handler({"task_id": "T1"})
        _post_merge(handler)

        resp = _extract_response(handler)
        assert resp["ok"] is True
        assert resp["merge_sha"] == "abc123"

        reloaded = load_queue(qp)
        assert reloaded[0].status == TaskStatus.MERGED

    @patch("server.routes.autopilot._get_queue_path")
    def test_merge_non_review_400(self, mock_qp, tmp_path):
        from server.routes.autopilot import _post_merge

        qp = str(tmp_path / "queue.json")
        save_queue(qp, [
            AutopilotTask(id="T1", title="Fix", status="next"),
        ])
        mock_qp.return_value = qp

        handler = _make_handler({"task_id": "T1"})
        _post_merge(handler)
        handler.send_response.assert_called_with(400)


# ════════════════════════════════════════════════════════════════════════════
# POST /api/autopilot/reject
# ════════════════════════════════════════════════════════════════════════════


class TestPostReject:
    @patch("server.engine.autopilot.git_safety.delete_branch")
    @patch("server.engine.autopilot.git_safety.switch_to_main")
    @patch("server.routes.autopilot._get_project_root")
    @patch("server.routes.autopilot._get_queue_path")
    def test_reject_review_task(self, mock_qp, mock_root, mock_main, mock_del, tmp_path):
        from server.routes.autopilot import _post_reject
        from server.engine.autopilot.git_safety import GitResult

        qp = str(tmp_path / "queue.json")
        save_queue(qp, [
            AutopilotTask(id="T1", title="Fix", status="review", branch="autopilot/T1"),
        ])
        mock_qp.return_value = qp
        mock_root.return_value = str(tmp_path)
        mock_main.return_value = GitResult(success=True)
        mock_del.return_value = GitResult(success=True)

        handler = _make_handler({"task_id": "T1", "reason": "Bad approach"})
        _post_reject(handler)

        resp = _extract_response(handler)
        assert resp["ok"] is True

        reloaded = load_queue(qp)
        assert reloaded[0].status == TaskStatus.REJECTED
