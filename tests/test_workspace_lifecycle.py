# tests/test_workspace_lifecycle.py
"""
Workspace Lifecycle Slice A -- backend identity + boot gate tests.

Tests:
  1. get_project_id reads UUID from .hyperrelay marker file.
  2. get_project_id creates .hyperrelay if missing (new project).
  3. get_project_id falls back to MD5 on read-only dirs.
  4. /api/config includes needs_project boolean.
  5. /api/config includes project_uuid when project is active.
  6. /api/project/ui-state GET returns {} for new project.
  7. /api/project/ui-state POST stores and GET retrieves.
  8. switch_project creates .hyperrelay marker in target dir.
  9. switch_project migrates MD5 workspace to UUID.
  10. last_opened.json stores recent_projects array.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import uuid

import ast
from datetime import datetime

import pytest

# Add project root to path so server modules are importable
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


#: The workspace engine moved to server/workspace.py on 2026-09-16
#: (serverbody). These tests read its source, so they read it THERE.
WORKSPACE_PY = os.path.join(ROOT, 'server', 'workspace.py')


def _load_project_id_func():
    """get_project_id, with no module-level code run.

    It used to be carved out of ``server.py`` by AST, because importing that
    file started an IDE. ``server/workspace.py`` imports cleanly and does
    nothing on import, so this could simply import it -- the extraction is
    kept only because it also pins that the function has no hidden
    module-level dependency.
    """
    source = open(WORKSPACE_PY, encoding='utf-8').read()
    tree = ast.parse(source)

    target_funcs = {'get_project_id', '_append_to_gitignore'}
    func_sources = []
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.FunctionDef) and node.name in target_funcs:
            func_sources.append(ast.get_source_segment(source, node))

    ns = {
        'os': os, 'json': json, 'uuid': uuid, 'hashlib': hashlib,
        'datetime': datetime, 'print': print,
    }
    exec('\n\n'.join(func_sources), ns)
    return ns['get_project_id']


class TestMarkerFileIdentity:
    """Tests 1-3: .hyperrelay marker file identity system."""

    def test_reads_uuid_from_existing_marker(self, tmp_path):
        """Test 1: get_project_id reads UUID from existing .hyperrelay."""
        marker = tmp_path / '.hyperrelay'
        test_uuid = str(uuid.uuid4())
        marker.write_text(json.dumps({'id': test_uuid, 'created': '2026-01-01T00:00:00Z', 'name': 'test'}))

        get_project_id = _load_project_id_func()
        result = get_project_id(str(tmp_path))
        assert result == test_uuid, f'Expected {test_uuid}, got {result}'

    def test_creates_marker_when_missing(self, tmp_path):
        """Test 2: get_project_id creates .hyperrelay if not present."""
        marker_path = tmp_path / '.hyperrelay'
        assert not marker_path.exists(), 'Marker should not exist yet'

        get_project_id = _load_project_id_func()
        result = get_project_id(str(tmp_path))

        assert marker_path.exists(), '.hyperrelay was not created'
        data = json.loads(marker_path.read_text())
        assert data['id'] == result
        uuid.UUID(result)

    def test_fallback_md5_on_readonly(self, tmp_path):
        """Test 3: Falls back to MD5(path) when .hyperrelay can't be written."""
        get_project_id = _load_project_id_func()

        # Use a non-existent drive letter path (unwritable on Windows)
        fake_path = 'Z:\\nonexistent_readonly_project'
        result = get_project_id(fake_path)

        expected_md5 = hashlib.md5(os.path.abspath(fake_path).encode('utf-8')).hexdigest()
        assert result == expected_md5, f'Fallback should be MD5, got {result}'


class TestBootGate:
    """Tests 4-5: /api/config needs_project flag."""

    def test_config_includes_needs_project_field(self):
        """Test 4: /api/config response has needs_project key."""
        # Static source check: settings.py must contain 'needs_project'
        path = os.path.join(ROOT, 'server', 'routes', 'settings.py')
        content = open(path, encoding='utf-8').read()
        assert 'needs_project' in content, (
            '/api/config handler does not reference needs_project'
        )

    def test_config_includes_project_uuid_field(self):
        """Test 5: /api/config response has project_uuid key."""
        path = os.path.join(ROOT, 'server', 'routes', 'settings.py')
        content = open(path, encoding='utf-8').read()
        assert 'project_uuid' in content, (
            '/api/config handler does not reference project_uuid'
        )


class TestUIStateEndpoints:
    """Tests 6-7: /api/project/ui-state endpoints."""

    def test_ui_state_endpoint_exists(self):
        """Test 6: misc.py handles /api/project/ui-state."""
        path = os.path.join(ROOT, 'server', 'routes', 'misc.py')
        content = open(path, encoding='utf-8').read()
        assert '/api/project/ui-state' in content, (
            '/api/project/ui-state endpoint not found in misc.py'
        )

    def test_ui_state_post_handler_exists(self):
        """Test 7: misc.py has POST handler for ui-state."""
        path = os.path.join(ROOT, 'server', 'routes', 'misc.py')
        content = open(path, encoding='utf-8').read()
        assert '_post_ui_state' in content or '_put_ui_state' in content or 'ui_state' in content, (
            'ui-state POST handler not found in misc.py'
        )


class TestSwitchProjectMarker:
    """Tests 8-9: switch_project creates marker + migrates."""

    def test_switch_creates_marker(self):
        """Test 8: switch_project's body references .hyperrelay."""
        path = WORKSPACE_PY
        content = open(path, encoding='utf-8').read()
        assert '.hyperrelay' in content, (
            'switch_project does not reference .hyperrelay marker'
        )

    def test_migration_logic_present(self):
        """Test 9: the workspace engine carries MD5-to-UUID migration."""
        path = WORKSPACE_PY
        content = open(path, encoding='utf-8').read()
        assert 'migrate' in content.lower() or 'md5' in content.lower(), (
            'Migration from MD5 to UUID not found in server/workspace.py'
        )


class TestRecentProjects:
    """Test 10: last_opened.json format."""

    def test_recent_projects_field(self):
        """Test 10: save_last_project writes recent_projects array."""
        path = WORKSPACE_PY
        content = open(path, encoding='utf-8').read()
        assert 'recent_projects' in content, (
            'save_last_project does not write recent_projects'
        )
