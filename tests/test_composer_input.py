# tests/test_composer_input.py
"""
Image Attachments Slice A -- ContentEditable composer swap tripwires.

6 Tier B static assertions:
  1. composer-input.js exists with getComposerText export.
  2. composer-input.js uses Range API (window.getSelection), NOT execCommand.
  3. index.html has contenteditable div (not textarea) for prompt-input.
  4. composer.css has contenteditable placeholder rule.
  5. at-autocomplete.js does NOT use input.value directly.
  6. stream-controller.js does NOT use input.value for text extraction.
"""
import os
import re
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestComposerSwap:
    """Slice A tripwires."""

    def test_composer_input_module_exists(self):
        """Tripwire 1: composer-input.js exists with getComposerText."""
        path = os.path.join(ROOT, 'js', 'components', 'composer-input.js')
        assert os.path.isfile(path), 'composer-input.js missing'
        content = open(path, encoding='utf-8').read()
        assert 'getComposerText' in content, 'getComposerText not found'

    def test_no_exec_command(self):
        """Tripwire 2 (EVOLVED per ADR-029; name kept for continuity):
        Range API (getSelection) is the PRIMARY mechanism, and execCommand is
        permitted ONLY for browser-native undo-compatible insertion/deletion
        ('insertText' / 'delete'), each with a Range-API fallback.

        The original absolute 'no execCommand at all' was superseded twice:
        (a) insertTextAtCursor adopted execCommand('insertText') for Ctrl+Z
        undo support (documented, Range fallback present); (b) the @-mention
        copy/cut handler (2026-07-05) adopted execCommand('delete') for the
        same undo reason; (c) dropmention (2026-09-22) adopted
        execCommand('insertHTML') in insertDroppedItems so a dropped picture or
        @-mention chip comes back out with ONE Ctrl+Z (plan D6) -- insertText
        cannot carry an element -- with the same Range-API fallback. STRENGTHENED,
        not gutted -- still requires the Range API and whitelists exactly the
        three undo-compatible insertion/deletion verbs, so a regression to the
        old value-based / arbitrary-execCommand approach still trips it."""
        path = os.path.join(ROOT, 'js', 'components', 'composer-input.js')
        assert os.path.isfile(path), 'composer-input.js missing'
        content = open(path, encoding='utf-8').read()
        assert 'getSelection' in content, 'Range API (getSelection) not found'
        verbs = re.findall(r"execCommand\(\s*'([^']+)'", content)
        disallowed = [v for v in verbs if v not in ('insertText', 'insertHTML', 'delete')]
        assert not disallowed, (
            f'execCommand used with non-undo verb(s): {disallowed} -- only '
            'insertText/insertHTML/delete (undo-compatible) are sanctioned'
        )

    def test_contenteditable_in_html(self):
        """Tripwire 3: index.html uses contenteditable div, not textarea."""
        path = os.path.join(ROOT, 'index.html')
        content = open(path, encoding='utf-8').read()
        assert 'contenteditable' in content, 'contenteditable attribute missing'
        # The old textarea should be gone
        prompt_area = content[content.find('id="prompt-input"'):
                              content.find('id="prompt-input"') + 200]
        assert '<textarea' not in prompt_area, (
            'prompt-input is still a textarea'
        )

    def test_placeholder_css(self):
        """Tripwire 4: composer.css has contenteditable placeholder."""
        path = os.path.join(ROOT, 'js', 'components', 'composer.css')
        content = open(path, encoding='utf-8').read()
        assert 'contenteditable' in content and 'data-placeholder' in content, (
            'ContentEditable placeholder CSS missing'
        )

    def test_at_autocomplete_no_input_value(self):
        """Tripwire 5: at-autocomplete.js does not use input.value."""
        path = os.path.join(ROOT, 'js', 'components', 'at-autocomplete.js')
        content = open(path, encoding='utf-8').read()
        # Allow 'input.value' only in comments, not in executable code
        lines = [l for l in content.split('\n')
                 if 'input.value' in l and not l.strip().startswith('//')]
        assert len(lines) == 0, (
            f'at-autocomplete.js still uses input.value: {lines}'
        )

    def test_stream_controller_no_input_value(self):
        """Tripwire 6: stream-controller.js does not use input.value."""
        path = os.path.join(ROOT, 'js', 'features', 'streaming',
                            'stream-controller.js')
        content = open(path, encoding='utf-8').read()
        lines = [l for l in content.split('\n')
                 if 'input.value' in l and not l.strip().startswith('//')]
        assert len(lines) == 0, (
            f'stream-controller.js still uses input.value: {lines}'
        )
