# tests/sprint12.7/test_workspace_lifecycle_frontend.py
"""
Workspace Lifecycle Slice B -- frontend gate + state migration tests.

5 Tier B static assertions:
  1. app.js references needs_project (server-driven gate).
  2. editor-pane.js references /api/project/ui-state (not localStorage).
  3. index.html contains welcome-screen markup.
  4. welcome.css exists with welcome-screen styling.
  5. app.js does NOT contain hr.lastWorkspaceRoot (quick-fix removed).
"""
import os
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestWorkspaceLifecycleFrontend:
    """Slice B frontend tripwires."""

    def test_app_uses_needs_project_gate(self):
        """Tripwire 1: app.js uses server-driven needs_project flag."""
        path = os.path.join(ROOT, 'js', 'app.js')
        content = open(path, encoding='utf-8').read()
        assert 'needs_project' in content, (
            'app.js does not reference needs_project server flag'
        )

    def test_editor_pane_uses_ui_state_api(self):
        """Tripwire 2: editor-pane.js fetches ui-state from API."""
        path = os.path.join(ROOT, 'js', 'components', 'editor-pane.js')
        content = open(path, encoding='utf-8').read()
        assert '/api/project/ui-state' in content, (
            'editor-pane.js does not reference /api/project/ui-state endpoint'
        )

    def test_welcome_screen_markup_exists(self):
        """Tripwire 3: index.html contains welcome-screen markup."""
        path = os.path.join(ROOT, 'index.html')
        content = open(path, encoding='utf-8').read()
        assert 'welcome-screen' in content or 'project-picker' in content, (
            'Welcome screen markup not found in index.html'
        )

    def test_welcome_css_exists(self):
        """Tripwire 4: welcome.css exists with styling."""
        path = os.path.join(ROOT, 'styles', 'welcome.css')
        assert os.path.isfile(path), 'styles/welcome.css does not exist'
        content = open(path, encoding='utf-8').read()
        assert '.welcome-screen' in content or '.project-picker' in content, (
            'welcome.css missing welcome-screen class'
        )

    def test_quick_fix_removed(self):
        """Tripwire 5: fragile hr.lastWorkspaceRoot check removed from app.js."""
        path = os.path.join(ROOT, 'js', 'app.js')
        content = open(path, encoding='utf-8').read()
        assert 'hr.lastWorkspaceRoot' not in content, (
            'app.js still contains fragile hr.lastWorkspaceRoot localStorage check'
        )
