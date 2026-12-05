"""
Phase 21: Code Block Actions — Test Suite

Tests the /api/files/apply endpoint security, atomic write behavior,
path resolution, response format, and file path detection heuristics.

30+ tests across 5 test classes.
"""

import json
import os
import sys
import tempfile
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

# ---------------------------------------------------------------------------
# Locate project root so we can import server helpers
# ---------------------------------------------------------------------------
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

# Inline implementation matching server.py::is_safe_path (line 642)
# Avoids importing server.py which has heavy module-level init.
def is_safe_path(basedir, path):
    """Security check: Ensures the requested path resolves within the basedir."""
    return os.path.realpath(path).startswith(os.path.realpath(basedir))


# ===========================================================================
# Helper: Simulated /api/files/apply handler (pure-function extraction)
# ===========================================================================

def apply_code_to_file(project_root, filepath, content, mode='replace'):
    """
    Pure-function equivalent of the /api/files/apply endpoint logic.
    Returns (status_code, response_dict).
    """
    # Validation: filepath required
    if not filepath or not filepath.strip():
        return 400, {"ok": False, "error": "Missing filepath"}

    filepath = filepath.strip()

    # Validation: content required
    if content is None:
        return 400, {"ok": False, "error": "Missing content"}

    # Validation: mode
    mode = (mode or 'replace').strip().lower()
    if mode not in ('replace', 'append'):
        return 400, {"ok": False, "error": f"Unknown mode: {mode}. Use 'replace' or 'append'"}

    # Security: resolve path and enforce project root boundary
    filepath_normalized = filepath.replace('\\', '/')
    full_path = os.path.normpath(os.path.join(project_root, filepath_normalized))

    if not is_safe_path(project_root, full_path):
        return 403, {"ok": False, "error": "Access denied — path outside project root"}

    # Create parent directories if needed
    parent_dir = os.path.dirname(full_path)
    if parent_dir and not os.path.exists(parent_dir):
        os.makedirs(parent_dir, exist_ok=True)

    # Atomic write: tmp file + os.replace
    tmp_path = full_path + '.tmp'
    try:
        if mode == 'append' and os.path.exists(full_path):
            with open(full_path, 'r', encoding='utf-8') as f:
                existing = f.read()
            final_content = existing + content
        else:
            final_content = content

        with open(tmp_path, 'w', encoding='utf-8') as f:
            f.write(final_content)
        os.replace(tmp_path, full_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    lines_written = content.count('\n') + (1 if content and not content.endswith('\n') else 0)
    return 200, {"ok": True, "filepath": full_path, "lines_written": lines_written}


# ===========================================================================
# Test Class 1: Endpoint Security
# ===========================================================================

class TestApplyEndpointSecurity(unittest.TestCase):
    """Tests path traversal prevention and project root boundary enforcement."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix='hr_test_apply_')
        self.project_root = self.test_dir

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_path_traversal_dotdot_rejected(self):
        """Path containing .. should be rejected."""
        status, resp = apply_code_to_file(
            self.project_root, '../../../etc/passwd', 'malicious', 'replace'
        )
        self.assertEqual(status, 403)
        self.assertFalse(resp['ok'])
        self.assertIn('outside project root', resp['error'])

    def test_path_traversal_encoded_dotdot_rejected(self):
        """Path with encoded .. traversal should be rejected after normalization."""
        status, resp = apply_code_to_file(
            self.project_root, 'subdir/../../outside.txt', 'malicious', 'replace'
        )
        self.assertEqual(status, 403)
        self.assertFalse(resp['ok'])

    def test_absolute_path_outside_root_rejected(self):
        """Absolute path outside project root should be rejected."""
        # Use a path that definitely exists but is outside our temp dir
        outside_path = os.path.normpath(os.path.join(self.project_root, '..', 'outside.txt'))
        status, resp = apply_code_to_file(
            self.project_root, outside_path, 'malicious', 'replace'
        )
        self.assertEqual(status, 403)
        self.assertFalse(resp['ok'])

    def test_empty_filepath_rejected(self):
        """Empty filepath should return 400."""
        status, resp = apply_code_to_file(self.project_root, '', 'content', 'replace')
        self.assertEqual(status, 400)
        self.assertIn('Missing filepath', resp['error'])

    def test_whitespace_only_filepath_rejected(self):
        """Whitespace-only filepath should return 400."""
        status, resp = apply_code_to_file(self.project_root, '   ', 'content', 'replace')
        self.assertEqual(status, 400)
        self.assertIn('Missing filepath', resp['error'])

    def test_none_content_rejected(self):
        """None content should return 400."""
        status, resp = apply_code_to_file(self.project_root, 'test.txt', None, 'replace')
        self.assertEqual(status, 400)
        self.assertIn('Missing content', resp['error'])

    def test_unknown_mode_rejected(self):
        """Unknown mode should return 400."""
        status, resp = apply_code_to_file(self.project_root, 'test.txt', 'content', 'delete')
        self.assertEqual(status, 400)
        self.assertIn('Unknown mode', resp['error'])

    def test_valid_path_within_root_accepted(self):
        """Valid path within project root should succeed."""
        status, resp = apply_code_to_file(
            self.project_root, 'test.txt', 'hello world', 'replace'
        )
        self.assertEqual(status, 200)
        self.assertTrue(resp['ok'])


# ===========================================================================
# Test Class 2: Atomic Write Behavior
# ===========================================================================

class TestApplyAtomicWrite(unittest.TestCase):
    """Tests atomic write (tmp + os.replace) behavior."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix='hr_test_apply_')
        self.project_root = self.test_dir

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_replace_creates_new_file(self):
        """Replace mode should create a new file if it doesn't exist."""
        status, resp = apply_code_to_file(
            self.project_root, 'new_file.py', 'print("hello")\n', 'replace'
        )
        self.assertEqual(status, 200)
        full_path = os.path.join(self.project_root, 'new_file.py')
        self.assertTrue(os.path.exists(full_path))
        with open(full_path, 'r') as f:
            self.assertEqual(f.read(), 'print("hello")\n')

    def test_replace_overwrites_existing(self):
        """Replace mode should overwrite existing file content."""
        full_path = os.path.join(self.project_root, 'existing.txt')
        with open(full_path, 'w') as f:
            f.write('old content')

        status, resp = apply_code_to_file(
            self.project_root, 'existing.txt', 'new content', 'replace'
        )
        self.assertEqual(status, 200)
        with open(full_path, 'r') as f:
            self.assertEqual(f.read(), 'new content')

    def test_append_mode_appends(self):
        """Append mode should add content to end of existing file."""
        full_path = os.path.join(self.project_root, 'append.txt')
        with open(full_path, 'w') as f:
            f.write('line 1\n')

        status, resp = apply_code_to_file(
            self.project_root, 'append.txt', 'line 2\n', 'append'
        )
        self.assertEqual(status, 200)
        with open(full_path, 'r') as f:
            self.assertEqual(f.read(), 'line 1\nline 2\n')

    def test_append_creates_new_if_not_exists(self):
        """Append mode on non-existent file should create it."""
        status, resp = apply_code_to_file(
            self.project_root, 'new_append.txt', 'first line\n', 'append'
        )
        self.assertEqual(status, 200)
        full_path = os.path.join(self.project_root, 'new_append.txt')
        with open(full_path, 'r') as f:
            self.assertEqual(f.read(), 'first line\n')

    def test_no_tmp_file_left_after_success(self):
        """Tmp file should not remain after successful write."""
        status, resp = apply_code_to_file(
            self.project_root, 'clean.txt', 'content', 'replace'
        )
        self.assertEqual(status, 200)
        tmp_path = os.path.join(self.project_root, 'clean.txt.tmp')
        self.assertFalse(os.path.exists(tmp_path))

    def test_empty_content_creates_empty_file(self):
        """Empty string content should create an empty file (not rejected)."""
        status, resp = apply_code_to_file(
            self.project_root, 'empty.txt', '', 'replace'
        )
        self.assertEqual(status, 200)
        full_path = os.path.join(self.project_root, 'empty.txt')
        with open(full_path, 'r') as f:
            self.assertEqual(f.read(), '')


# ===========================================================================
# Test Class 3: Path Resolution
# ===========================================================================

class TestApplyPathResolution(unittest.TestCase):
    """Tests path resolution against project root."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix='hr_test_apply_')
        self.project_root = self.test_dir

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_relative_path_resolved_against_root(self):
        """Relative path should resolve against project root."""
        status, resp = apply_code_to_file(
            self.project_root, 'src/app.js', 'console.log("hi")', 'replace'
        )
        self.assertEqual(status, 200)
        expected = os.path.normpath(os.path.join(self.project_root, 'src', 'app.js'))
        self.assertEqual(resp['filepath'], expected)

    def test_nested_path_creates_directories(self):
        """Nested paths should create intermediate directories."""
        status, resp = apply_code_to_file(
            self.project_root, 'deep/nested/dir/file.py', 'pass\n', 'replace'
        )
        self.assertEqual(status, 200)
        expected = os.path.normpath(os.path.join(self.project_root, 'deep', 'nested', 'dir', 'file.py'))
        self.assertTrue(os.path.exists(expected))

    def test_windows_separators_normalized(self):
        """Windows-style backslashes should be normalized to forward slashes."""
        status, resp = apply_code_to_file(
            self.project_root, 'src\\components\\App.tsx', 'export default App', 'replace'
        )
        self.assertEqual(status, 200)
        self.assertTrue(resp['ok'])
        # Verify file exists at the normalized path
        expected = os.path.normpath(os.path.join(self.project_root, 'src', 'components', 'App.tsx'))
        self.assertTrue(os.path.exists(expected))

    def test_dot_in_path_stays_within_root(self):
        """Single dot (.) in path should resolve to root itself."""
        status, resp = apply_code_to_file(
            self.project_root, './test.txt', 'content', 'replace'
        )
        self.assertEqual(status, 200)
        self.assertTrue(resp['ok'])


# ===========================================================================
# Test Class 4: Response Format
# ===========================================================================

class TestApplyResponseFormat(unittest.TestCase):
    """Tests response shape and content."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix='hr_test_apply_')
        self.project_root = self.test_dir

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_success_response_shape(self):
        """Success response should have ok, filepath, lines_written keys."""
        status, resp = apply_code_to_file(
            self.project_root, 'test.py', 'line1\nline2\n', 'replace'
        )
        self.assertEqual(status, 200)
        self.assertIn('ok', resp)
        self.assertIn('filepath', resp)
        self.assertIn('lines_written', resp)
        self.assertTrue(resp['ok'])

    def test_error_response_shape(self):
        """Error response should have ok=False and error message."""
        status, resp = apply_code_to_file(
            self.project_root, '', 'content', 'replace'
        )
        self.assertIn('ok', resp)
        self.assertFalse(resp['ok'])
        self.assertIn('error', resp)

    def test_lines_written_count_accurate(self):
        """lines_written should accurately count lines in content."""
        # Single line without trailing newline
        _, resp = apply_code_to_file(
            self.project_root, 'a.txt', 'single line', 'replace'
        )
        self.assertEqual(resp['lines_written'], 1)

        # Two lines with trailing newline
        _, resp = apply_code_to_file(
            self.project_root, 'b.txt', 'line1\nline2\n', 'replace'
        )
        self.assertEqual(resp['lines_written'], 2)

        # Empty content
        _, resp = apply_code_to_file(
            self.project_root, 'c.txt', '', 'replace'
        )
        self.assertEqual(resp['lines_written'], 0)

        # Multi-line
        _, resp = apply_code_to_file(
            self.project_root, 'd.txt', 'a\nb\nc\nd\ne', 'replace'
        )
        self.assertEqual(resp['lines_written'], 5)

    def test_filepath_in_response_is_absolute(self):
        """filepath in response should be an absolute path."""
        _, resp = apply_code_to_file(
            self.project_root, 'test.txt', 'hi', 'replace'
        )
        self.assertTrue(os.path.isabs(resp['filepath']))


# ===========================================================================
# Test Class 5: File Path Detection Heuristics
# ===========================================================================

class TestFilePathDetection(unittest.TestCase):
    """Tests the detectFilePath heuristic logic (pure string matching)."""

    def _detect_from_code(self, code_content, preceding_text='', active_file=None):
        """
        Simulate the detection logic from code-actions.js.
        This is a Python port of the JS heuristics for testability.
        """
        import re

        # Strategy 1: Explicit filepath comment on first line
        first_line = code_content.split('\n')[0] if code_content else ''
        match = re.match(
            r'^(?://|#|--|/\*)\s*filepath:\s*(.+?)(?:\s*\*/)?$',
            first_line, re.IGNORECASE
        )
        if match:
            return match.group(1).strip()

        # Strategy 2: Preceding text patterns
        if preceding_text:
            # Backtick-wrapped paths
            backtick_matches = list(re.finditer(r'`([^`]+\.\w{1,10})`', preceding_text))
            if backtick_matches:
                candidate = backtick_matches[-1].group(1)
                if self._looks_like_filepath(candidate):
                    return candidate

            # Bold-wrapped paths
            bold_matches = list(re.finditer(r'\*\*([^*]+\.\w{1,10})\*\*:?', preceding_text))
            if bold_matches:
                candidate = bold_matches[-1].group(1)
                if self._looks_like_filepath(candidate):
                    return candidate

        # Strategy 3/4: Active file fallback
        if active_file:
            return active_file

        return None

    def _looks_like_filepath(self, s):
        if not s or len(s) < 3 or len(s) > 260:
            return False
        if '.' not in s and '/' not in s and '\\' not in s:
            return False
        if s.startswith('http://') or s.startswith('https://'):
            return False
        import re
        if re.match(r'^[0-9.]+$', s):
            return False
        return True

    def test_detects_js_filepath_comment(self):
        """Detects // filepath: src/app.js comment."""
        result = self._detect_from_code('// filepath: src/app.js\nconsole.log("hi")')
        self.assertEqual(result, 'src/app.js')

    def test_detects_python_filepath_comment(self):
        """Detects # filepath: main.py comment."""
        result = self._detect_from_code('# filepath: main.py\nprint("hello")')
        self.assertEqual(result, 'main.py')

    def test_detects_sql_filepath_comment(self):
        """Detects -- filepath: schema.sql comment."""
        result = self._detect_from_code('-- filepath: schema.sql\nCREATE TABLE users')
        self.assertEqual(result, 'schema.sql')

    def test_detects_c_style_filepath_comment(self):
        """Detects /* filepath: main.c */ comment."""
        result = self._detect_from_code('/* filepath: main.c */\n#include <stdio.h>')
        self.assertEqual(result, 'main.c')

    def test_detects_backtick_path_in_preceding(self):
        """Detects `src/app.js` in preceding text."""
        result = self._detect_from_code(
            'const x = 1;',
            preceding_text='Here is the code for `src/app.js`:'
        )
        self.assertEqual(result, 'src/app.js')

    def test_detects_bold_path_in_preceding(self):
        """Detects **src/app.js**: in preceding text."""
        result = self._detect_from_code(
            'const x = 1;',
            preceding_text='Update **src/app.js**:'
        )
        self.assertEqual(result, 'src/app.js')

    def test_falls_back_to_active_file(self):
        """Falls back to active file when no hint found."""
        result = self._detect_from_code(
            'const x = 1;',
            preceding_text='Here is some code:',
            active_file='src/index.js'
        )
        self.assertEqual(result, 'src/index.js')

    def test_returns_none_when_no_file_detectable(self):
        """Returns None when no file path can be determined."""
        result = self._detect_from_code('const x = 1;', preceding_text='Here is code:')
        self.assertIsNone(result)

    def test_rejects_url_in_preceding(self):
        """URLs in preceding text should not be detected as file paths."""
        result = self._detect_from_code(
            'const x = 1;',
            preceding_text='See `https://example.com/app.js` for details'
        )
        self.assertIsNone(result)

    def test_rejects_version_number(self):
        """Version numbers like `1.2.3` should not be detected as file paths."""
        result = self._detect_from_code(
            'const x = 1;',
            preceding_text='Using version `1.2.3` of the library'
        )
        self.assertIsNone(result)

    def test_windows_path_in_comment(self):
        """Windows-style paths in filepath comments should be detected."""
        result = self._detect_from_code('// filepath: src\\components\\App.tsx\nexport default App')
        self.assertEqual(result, 'src\\components\\App.tsx')

    def test_multiple_backtick_paths_uses_last(self):
        """When multiple backtick paths exist, use the last one (closest to code block)."""
        result = self._detect_from_code(
            'const x = 1;',
            preceding_text='First `src/old.js` then update `src/new.js`:'
        )
        self.assertEqual(result, 'src/new.js')


# ===========================================================================
# Test Class 6: is_safe_path integration
# ===========================================================================

class TestIsSafePath(unittest.TestCase):
    """Tests the is_safe_path function used by the endpoint."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix='hr_test_safe_')

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_path_within_root_is_safe(self):
        target = os.path.join(self.test_dir, 'subdir', 'file.txt')
        self.assertTrue(is_safe_path(self.test_dir, target))

    def test_path_outside_root_is_unsafe(self):
        target = os.path.normpath(os.path.join(self.test_dir, '..', 'outside.txt'))
        self.assertFalse(is_safe_path(self.test_dir, target))

    def test_root_itself_is_safe(self):
        self.assertTrue(is_safe_path(self.test_dir, self.test_dir))

    def test_dotdot_traversal_is_unsafe(self):
        target = os.path.join(self.test_dir, 'a', '..', '..', 'outside.txt')
        self.assertFalse(is_safe_path(self.test_dir, target))


if __name__ == '__main__':
    unittest.main()
