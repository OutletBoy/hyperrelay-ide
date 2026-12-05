"""
T9.0 Autopilot — Phase C Tests
=================================
Covers:
  C.1  Plan Parser      — Markdown → AutopilotTask extraction
  C.2  Import API       — POST /api/autopilot/import, GET /api/autopilot/parse
  C.3  Dependency Resolver — topological sort, sequential inference
  C.3  Import UI        — frontend structural verification

Run:  py -m pytest tests/test_t9_autopilot_phase_c.py -v
"""

from __future__ import annotations

import json
import re
import sys
import textwrap
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from server.engine.autopilot.contracts import AutopilotTask
from server.engine.autopilot.queue import save_queue, load_queue


# ════════════════════════════════════════════════════════════════════════════
# Test Fixtures — Sample Plan Markdown
# ════════════════════════════════════════════════════════════════════════════

SAMPLE_PLAN = textwrap.dedent("""\
    # T99: Sample Feature — Test Plan

    > **Status**: NOT STARTED
    > **Tier**: T99

    ---

    ## 8. Implementation Phases

    ### Phase A: Foundation — ~6h

    | Sub-phase | What | Hours |
    |-----------|------|-------|
    | **A.1** | Create the data model (`server/engine/sample/model.py`) | 2h |
    | **A.2** | Build the service layer (`server/engine/sample/service.py`) | 2h |
    | **A.3** | Add API routes (`server/routes/sample.py`) | 2h |

    ### Phase B: UI — ~4h

    | Sub-phase | What | Hours |
    |-----------|------|-------|
    | **B.1** | Create panel component (`js/components/sample-panel.js`) | 2h |
    | **B.2** | Wire SSE events | 2h |

    ---

    ## 9. File Map

    ### New Files

    | File | Purpose | Phase |
    |------|---------|-------|
    | `server/engine/sample/model.py` | Data model | A.1 |
    | `server/engine/sample/service.py` | Service layer | A.2 |
    | `server/routes/sample.py` | API routes | A.3 |
    | `js/components/sample-panel.js` | UI panel | B.1 |
    | `tests/test_sample.py` | Tests | A.3 |
""")

SAMPLE_PLAN_WITH_JSON = textwrap.dedent("""\
    # T88: Plan With JSON Tasks

    ```json
    {
      "id": "T88-1",
      "title": "First task",
      "scope": "backend",
      "files": ["server/foo.py"],
      "done_when": "Tests pass"
    }
    ```

    ```json
    {
      "id": "T88-2",
      "title": "Second task",
      "depends_on": ["T88-1"],
      "scope": "frontend",
      "files": ["js/bar.js"]
    }
    ```
""")

EMPTY_PLAN = textwrap.dedent("""\
    # T77: Empty Plan

    This plan has no phases or tasks.
""")


# ════════════════════════════════════════════════════════════════════════════
# Test Helpers
# ════════════════════════════════════════════════════════════════════════════


def _make_handler(body_dict=None):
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
    call_args = handler.wfile.write.call_args
    if call_args is None:
        return {}
    raw = call_args[0][0]
    return json.loads(raw.decode("utf-8"))


# ════════════════════════════════════════════════════════════════════════════
# C.1 — Plan Parser: Phase Table Extraction
# ════════════════════════════════════════════════════════════════════════════


class TestPlanParserPhases:
    def test_extracts_all_subphases(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN, plan_ref="test.md")

        assert result.ok
        assert len(result.tasks) == 5
        ids = [t.id for t in result.tasks]
        assert "A.1" in ids
        assert "A.2" in ids
        assert "A.3" in ids
        assert "B.1" in ids
        assert "B.2" in ids

    def test_extracts_plan_title(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN)
        assert "T99" in result.plan_title

    def test_sets_plan_ref(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN, plan_ref="docs/plans/test.md")
        for task in result.tasks:
            assert "docs/plans/test.md" in task.plan_ref

    def test_extracts_estimated_minutes(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN)
        a1 = next(t for t in result.tasks if t.id == "A.1")
        assert a1.estimated_minutes == 120  # 2h * 60

    def test_cleans_markdown_from_title(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN)
        a1 = next(t for t in result.tasks if t.id == "A.1")
        assert "`" not in a1.title
        assert "**" not in a1.title


# ════════════════════════════════════════════════════════════════════════════
# C.1 — Plan Parser: File Map Enrichment
# ════════════════════════════════════════════════════════════════════════════


class TestPlanParserFileMap:
    def test_attaches_files_to_tasks(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN)

        a1 = next(t for t in result.tasks if t.id == "A.1")
        assert "server/engine/sample/model.py" in a1.files

        a3 = next(t for t in result.tasks if t.id == "A.3")
        assert "server/routes/sample.py" in a3.files

    def test_infers_scope_from_files(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN)

        a1 = next(t for t in result.tasks if t.id == "A.1")
        assert a1.scope == "backend"

        b1 = next(t for t in result.tasks if t.id == "B.1")
        assert b1.scope == "frontend"


# ════════════════════════════════════════════════════════════════════════════
# C.1 — Plan Parser: Inline JSON Extraction
# ════════════════════════════════════════════════════════════════════════════


class TestPlanParserJSON:
    def test_extracts_json_tasks(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN_WITH_JSON)

        assert result.ok
        assert len(result.tasks) == 2
        assert result.tasks[0].id == "T88-1"
        assert result.tasks[1].id == "T88-2"

    def test_json_tasks_preserve_fields(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN_WITH_JSON)

        t1 = result.tasks[0]
        assert t1.scope == "backend"
        assert t1.files == ["server/foo.py"]
        assert t1.done_when == "Tests pass"

    def test_json_tasks_preserve_explicit_deps(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN_WITH_JSON)

        t2 = next(t for t in result.tasks if t.id == "T88-2")
        assert "T88-1" in t2.depends_on

    def test_json_takes_priority_over_phase_tables(self):
        """If a plan has both JSON blocks and phase tables, JSON wins."""
        from server.engine.autopilot.plan_parser import parse_plan
        mixed = SAMPLE_PLAN_WITH_JSON + "\n" + SAMPLE_PLAN
        result = parse_plan(mixed)
        # JSON tasks extracted first, they win
        assert result.tasks[0].id == "T88-1"


# ════════════════════════════════════════════════════════════════════════════
# C.1 — Plan Parser: Empty / Invalid Plans
# ════════════════════════════════════════════════════════════════════════════


class TestPlanParserEdgeCases:
    def test_empty_plan_returns_warning(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(EMPTY_PLAN)
        assert not result.ok
        assert len(result.warnings) > 0

    def test_empty_string(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan("")
        assert not result.ok

    def test_plan_file_not_found(self):
        from server.engine.autopilot.plan_parser import parse_plan_file
        result = parse_plan_file("/nonexistent/plan.md")
        assert not result.ok
        assert any("not found" in w for w in result.warnings)

    def test_non_markdown_file(self, tmp_path):
        from server.engine.autopilot.plan_parser import parse_plan_file
        txt_file = tmp_path / "file.txt"
        txt_file.write_text("not markdown", encoding="utf-8")
        result = parse_plan_file(str(txt_file))
        assert not result.ok
        assert any("markdown" in w.lower() for w in result.warnings)

    def test_real_plan_file(self, tmp_path):
        from server.engine.autopilot.plan_parser import parse_plan_file
        plan_file = tmp_path / "test-plan.md"
        plan_file.write_text(SAMPLE_PLAN, encoding="utf-8")

        result = parse_plan_file(str(plan_file))
        assert result.ok
        assert len(result.tasks) == 5


# ════════════════════════════════════════════════════════════════════════════
# C.3 — Dependency Resolver
# ════════════════════════════════════════════════════════════════════════════


class TestDependencyResolver:
    def test_sequential_dependencies_inferred(self):
        from server.engine.autopilot.plan_parser import resolve_dependencies
        tasks = [
            AutopilotTask(id="A.1", title="First"),
            AutopilotTask(id="A.2", title="Second"),
            AutopilotTask(id="A.3", title="Third"),
        ]
        resolved = resolve_dependencies(tasks)
        assert resolved[0].depends_on == []
        assert resolved[1].depends_on == ["A.1"]
        assert resolved[2].depends_on == ["A.2"]

    def test_cross_phase_dependency(self):
        from server.engine.autopilot.plan_parser import resolve_dependencies
        tasks = [
            AutopilotTask(id="A.1", title="Phase A first"),
            AutopilotTask(id="A.2", title="Phase A second"),
            AutopilotTask(id="B.1", title="Phase B first"),
        ]
        resolved = resolve_dependencies(tasks)
        b1 = next(t for t in resolved if t.id == "B.1")
        assert b1.depends_on == ["A.2"]  # First of B depends on last of A

    def test_explicit_deps_not_overwritten(self):
        from server.engine.autopilot.plan_parser import resolve_dependencies
        tasks = [
            AutopilotTask(id="A.1", title="First"),
            AutopilotTask(id="A.2", title="Second", depends_on=["X.1"]),
        ]
        resolved = resolve_dependencies(tasks)
        a2 = next(t for t in resolved if t.id == "A.2")
        assert a2.depends_on == ["X.1"]  # Explicit preserved

    def test_empty_list(self):
        from server.engine.autopilot.plan_parser import resolve_dependencies
        assert resolve_dependencies([]) == []


class TestTopologicalSort:
    def test_sorts_by_dependencies(self):
        from server.engine.autopilot.plan_parser import topological_sort
        tasks = [
            AutopilotTask(id="B.1", title="Second", depends_on=["A.1"]),
            AutopilotTask(id="A.1", title="First"),
        ]
        sorted_tasks = topological_sort(tasks)
        assert sorted_tasks[0].id == "A.1"
        assert sorted_tasks[1].id == "B.1"

    def test_stable_ordering_within_level(self):
        from server.engine.autopilot.plan_parser import topological_sort
        tasks = [
            AutopilotTask(id="A.1", title="First"),
            AutopilotTask(id="A.2", title="Second"),
            AutopilotTask(id="A.3", title="Third"),
        ]
        sorted_tasks = topological_sort(tasks)
        assert [t.id for t in sorted_tasks] == ["A.1", "A.2", "A.3"]

    def test_circular_deps_return_original(self):
        from server.engine.autopilot.plan_parser import topological_sort
        tasks = [
            AutopilotTask(id="A.1", title="First", depends_on=["A.2"]),
            AutopilotTask(id="A.2", title="Second", depends_on=["A.1"]),
        ]
        sorted_tasks = topological_sort(tasks)
        # Should return original order (cycle detection)
        assert len(sorted_tasks) == 2

    def test_empty_list(self):
        from server.engine.autopilot.plan_parser import topological_sort
        assert topological_sort([]) == []

    def test_complex_dag(self):
        from server.engine.autopilot.plan_parser import topological_sort
        tasks = [
            AutopilotTask(id="C.1", title="C1", depends_on=["A.1", "B.1"]),
            AutopilotTask(id="A.1", title="A1"),
            AutopilotTask(id="B.1", title="B1", depends_on=["A.1"]),
        ]
        sorted_tasks = topological_sort(tasks)
        ids = [t.id for t in sorted_tasks]
        assert ids.index("A.1") < ids.index("B.1")
        assert ids.index("B.1") < ids.index("C.1")


# ════════════════════════════════════════════════════════════════════════════
# C.1 — Scope Inference
# ════════════════════════════════════════════════════════════════════════════


class TestScopeInference:
    def test_backend_from_py_files(self):
        from server.engine.autopilot.plan_parser import _infer_scope
        assert _infer_scope(["server/foo.py"]) == "backend"

    def test_frontend_from_js_files(self):
        from server.engine.autopilot.plan_parser import _infer_scope
        assert _infer_scope(["js/components/bar.js"]) == "frontend"

    def test_full_from_mixed_files(self):
        from server.engine.autopilot.plan_parser import _infer_scope
        assert _infer_scope(["server/foo.py", "js/bar.js"]) == "full"

    def test_docs_from_md_files(self):
        from server.engine.autopilot.plan_parser import _infer_scope
        assert _infer_scope(["docs/guide.md"]) == "docs"

    def test_description_hint_overrides(self):
        from server.engine.autopilot.plan_parser import _infer_scope
        assert _infer_scope([], "Create frontend panel") == "frontend"

    def test_default_is_backend(self):
        from server.engine.autopilot.plan_parser import _infer_scope
        assert _infer_scope([]) == "backend"


# ════════════════════════════════════════════════════════════════════════════
# C.1 — Priority Assignment
# ════════════════════════════════════════════════════════════════════════════


class TestPriorityAssignment:
    def test_monotonic_priorities(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN)
        priorities = [t.priority for t in result.tasks]
        assert priorities == sorted(priorities)
        assert priorities[0] == 1

    def test_all_unique(self):
        from server.engine.autopilot.plan_parser import parse_plan
        result = parse_plan(SAMPLE_PLAN)
        priorities = [t.priority for t in result.tasks]
        assert len(set(priorities)) == len(priorities)


# ════════════════════════════════════════════════════════════════════════════
# C.2 — Route: GET /api/autopilot/parse
# ════════════════════════════════════════════════════════════════════════════


class TestGetParse:
    def test_parse_plan_file(self, tmp_path):
        from server.routes.autopilot import _get_parse

        plan_file = tmp_path / "plan.md"
        plan_file.write_text(SAMPLE_PLAN, encoding="utf-8")

        handler = _make_handler()
        handler.path = f"/api/autopilot/parse?path={plan_file}"
        result = _get_parse(handler, {"path": [str(plan_file)]})
        assert result is True

        resp = _extract_response(handler)
        assert resp["ok"] is True
        assert resp["task_count"] == 5

    def test_parse_missing_path_400(self):
        from server.routes.autopilot import _get_parse
        handler = _make_handler()
        handler.path = "/api/autopilot/parse"
        _get_parse(handler, {})
        handler.send_response.assert_called_with(400)


# ════════════════════════════════════════════════════════════════════════════
# C.2 — Route: POST /api/autopilot/import
# ════════════════════════════════════════════════════════════════════════════


class TestPostImport:
    @patch("server.routes.autopilot._get_queue_path")
    def test_import_from_file(self, mock_qp, tmp_path):
        from server.routes.autopilot import _post_import

        plan_file = tmp_path / "plan.md"
        plan_file.write_text(SAMPLE_PLAN, encoding="utf-8")
        qp = str(tmp_path / "queue.json")
        save_queue(qp, [])
        mock_qp.return_value = qp

        handler = _make_handler({"path": str(plan_file)})
        _post_import(handler)

        resp = _extract_response(handler)
        assert resp["ok"] is True
        assert resp["imported_count"] == 5
        assert len(resp["imported_ids"]) == 5

        # Verify queue was populated
        loaded = load_queue(qp)
        assert len(loaded) == 5

    @patch("server.routes.autopilot._get_queue_path")
    def test_import_from_markdown(self, mock_qp, tmp_path):
        from server.routes.autopilot import _post_import

        qp = str(tmp_path / "queue.json")
        save_queue(qp, [])
        mock_qp.return_value = qp

        handler = _make_handler({"markdown": SAMPLE_PLAN, "plan_ref": "inline"})
        _post_import(handler)

        resp = _extract_response(handler)
        assert resp["ok"] is True
        assert resp["imported_count"] == 5

    @patch("server.routes.autopilot._get_queue_path")
    def test_import_skips_duplicates(self, mock_qp, tmp_path):
        from server.routes.autopilot import _post_import

        plan_file = tmp_path / "plan.md"
        plan_file.write_text(SAMPLE_PLAN, encoding="utf-8")
        qp = str(tmp_path / "queue.json")
        save_queue(qp, [AutopilotTask(id="A.1", title="Existing")])
        mock_qp.return_value = qp

        handler = _make_handler({"path": str(plan_file)})
        _post_import(handler)

        resp = _extract_response(handler)
        assert resp["ok"] is True
        assert resp["imported_count"] == 4  # A.1 already exists
        assert resp["skipped_count"] == 1
        assert "A.1" in resp["skipped_ids"]

    def test_import_missing_body_400(self):
        from server.routes.autopilot import _post_import
        handler = _make_handler({"not_path": "x"})
        _post_import(handler)
        handler.send_response.assert_called_with(400)

    @patch("server.routes.autopilot._get_queue_path")
    def test_import_empty_plan(self, mock_qp, tmp_path):
        from server.routes.autopilot import _post_import

        qp = str(tmp_path / "queue.json")
        save_queue(qp, [])
        mock_qp.return_value = qp

        handler = _make_handler({"markdown": EMPTY_PLAN})
        _post_import(handler)

        resp = _extract_response(handler)
        assert resp["ok"] is False
        assert resp["reason"] == "no_tasks"


# ════════════════════════════════════════════════════════════════════════════
# C.2 — Route Dispatch Registration
# ════════════════════════════════════════════════════════════════════════════


class TestRouteDispatch:
    @patch("server.routes.autopilot._get_parse")
    def test_routes_parse_path(self, mock_fn):
        from server.routes.autopilot import handle_get
        mock_fn.return_value = True
        handler = _make_handler()
        result = handle_get(handler, "/api/autopilot/parse", {"path": ["x.md"]})
        mock_fn.assert_called_once()
        assert result is True

    @patch("server.routes.autopilot._post_import")
    def test_routes_import_path(self, mock_fn):
        from server.routes.autopilot import handle_post
        mock_fn.return_value = True
        handler = _make_handler()
        result = handle_post(handler, "/api/autopilot/import")
        mock_fn.assert_called_once()
        assert result is True


# ════════════════════════════════════════════════════════════════════════════
# C.3 — Frontend Structure Verification
# ════════════════════════════════════════════════════════════════════════════


class TestFrontendImportUI:
    def test_panel_js_has_import_function(self):
        js_path = Path(__file__).resolve().parent.parent / "js" / "components" / "autopilot-panel.js"
        content = js_path.read_text(encoding="utf-8")
        assert "_autopilotImportPlan" in content
        assert "/api/autopilot/import" in content

    def test_index_html_has_import_button(self):
        # nightlyred-phone (38c7167db) moved the panel shells out of
        # index.html into slide-out-panels.js, which app.js imports
        shell = Path(__file__).resolve().parent.parent / "js" / "components" / "slide-out-panels.js"
        content = shell.read_text(encoding="utf-8")
        assert re.search(r"headerButton\([^\n]*'fa-solid fa-file-import', callGlobal\('_autopilotImportPlan'\)\)", content)


# ════════════════════════════════════════════════════════════════════════════
# C.1 — ParseResult
# ════════════════════════════════════════════════════════════════════════════


class TestParseResult:
    def test_to_dict(self):
        from server.engine.autopilot.plan_parser import ParseResult
        r = ParseResult(
            tasks=[AutopilotTask(id="A", title="Test")],
            plan_ref="test.md",
            plan_title="Test Plan",
            warnings=["warn1"],
        )
        d = r.to_dict()
        assert d["ok"] is True
        assert d["task_count"] == 1
        assert d["plan_title"] == "Test Plan"
        assert d["warnings"] == ["warn1"]

    def test_empty_result(self):
        from server.engine.autopilot.plan_parser import ParseResult
        r = ParseResult()
        assert not r.ok
        assert r.to_dict()["task_count"] == 0


# ════════════════════════════════════════════════════════════════════════════
# C.1 — Module Existence
# ════════════════════════════════════════════════════════════════════════════


class TestModuleExists:
    def test_plan_parser_exists(self):
        path = (
            Path(__file__).resolve().parent.parent
            / "server" / "engine" / "autopilot" / "plan_parser.py"
        )
        assert path.exists()

    def test_plan_parser_importable(self):
        from server.engine.autopilot.plan_parser import (
            parse_plan,
            parse_plan_file,
            resolve_dependencies,
            topological_sort,
            ParseResult,
        )
        assert callable(parse_plan)
        assert callable(parse_plan_file)
        assert callable(resolve_dependencies)
        assert callable(topological_sort)
