"""
Sprint 12.7 K6 -- Token Budget Bar tripwires.

5 Tier B static-text assertions verifying:
  1. CSS file exists with .token-budget class.
  2. JS module exists with initTokenBudgetBar + updateTokenBudget exports.
  3. index.html contains class="token-budget" inside #composer-token-budget.
  4. CSS uses var(--zinc-*) tokens (no hardcoded hex colors).
  5. stream-controller.js contains onContextStats callback registration.
"""
import os
import re
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestK6TokenBudget:
    """K6 Tier B tripwires -- static file content assertions."""

    def test_css_file_exists(self):
        """Tripwire 1: token-budget.css exists with .token-budget class."""
        path = os.path.join(ROOT, 'styles', 'token-budget.css')
        assert os.path.isfile(path), (
            f'styles/token-budget.css does not exist at {path}'
        )
        content = open(path, encoding='utf-8').read()
        assert '.token-budget' in content, (
            '.token-budget class not found in styles/token-budget.css'
        )

    def test_js_module_exports(self):
        """Tripwire 2: JS module exists with both public API exports."""
        path = os.path.join(ROOT, 'js', 'components', 'token-budget-bar.js')
        assert os.path.isfile(path), (
            f'token-budget-bar.js does not exist at {path}'
        )
        content = open(path, encoding='utf-8').read()
        assert 'export function initTokenBudgetBar' in content, (
            'initTokenBudgetBar export not found in token-budget-bar.js'
        )
        assert 'export function updateTokenBudget' in content, (
            'updateTokenBudget export not found in token-budget-bar.js'
        )

    def test_markup_in_index_html(self):
        """Tripwire 3: index.html has .token-budget markup inside composer slot."""
        path = os.path.join(ROOT, 'index.html')
        assert os.path.isfile(path), 'index.html missing'
        content = open(path, encoding='utf-8').read()
        # Find the composer-token-budget slot and check it contains markup
        slot_start = content.find('id="composer-token-budget"')
        assert slot_start != -1, '#composer-token-budget slot not found'
        # Check within 500 chars after the slot opening for the class
        window = content[slot_start:slot_start + 500]
        assert 'class="token-budget"' in window or "class='token-budget'" in window, (
            'token-budget markup not found inside #composer-token-budget slot'
        )

    def test_css_token_discipline(self):
        """Tripwire 4: CSS uses var(--zinc-*) tokens, no hardcoded hex."""
        path = os.path.join(ROOT, 'styles', 'token-budget.css')
        assert os.path.isfile(path), 'token-budget.css missing'
        content = open(path, encoding='utf-8').read()
        assert 'var(--zinc-' in content, (
            'No var(--zinc-*) token references found in token-budget.css'
        )
        # Check no hardcoded hex colors (allow #-comments but not #rrggbb values)
        hex_matches = re.findall(r':\s*#[0-9a-fA-F]{3,8}\b', content)
        assert len(hex_matches) == 0, (
            f'Hardcoded hex color(s) found in token-budget.css: {hex_matches}'
        )

    def test_sse_callback_registered(self):
        """Tripwire 5: stream-controller.js has onContextStats callback."""
        path = os.path.join(ROOT, 'js', 'features', 'streaming',
                            'stream-controller.js')
        assert os.path.isfile(path), 'stream-controller.js missing'
        content = open(path, encoding='utf-8').read()
        assert 'onContextStats' in content, (
            'onContextStats callback not found in stream-controller.js'
        )
