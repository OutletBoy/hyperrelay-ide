# tests/test_image_attachments.py
"""
Image Attachments Slice B -- image paste/attach tripwires.

5 Tier B static assertions:
  1. composer-input.js contains insertImageAtCursor function.
  2. composer-input.js contains getImageAttachments function.
  3. composer-input.js handles image paste (clipboardData + image/).
  4. composer.css contains .composer-inline-img class.
  5. poll-history.js does NOT contain the old paste handler.
"""
import os
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestImageAttachments:
    """Slice B tripwires."""

    def test_insert_image_function(self):
        """Tripwire 1: composer-input.js has insertImageAtCursor."""
        path = os.path.join(ROOT, 'js', 'components', 'composer-input.js')
        assert os.path.isfile(path), 'composer-input.js missing'
        content = open(path, encoding='utf-8').read()
        assert 'insertImageAtCursor' in content, (
            'insertImageAtCursor not found'
        )

    def test_get_image_attachments_function(self):
        """Tripwire 2: composer-input.js has getImageAttachments."""
        path = os.path.join(ROOT, 'js', 'components', 'composer-input.js')
        content = open(path, encoding='utf-8').read()
        assert 'getImageAttachments' in content, (
            'getImageAttachments not found'
        )

    def test_image_paste_handler(self):
        """Tripwire 3: composer-input.js handles image paste."""
        path = os.path.join(ROOT, 'js', 'components', 'composer-input.js')
        content = open(path, encoding='utf-8').read()
        assert 'image/' in content and 'createObjectURL' in content, (
            'Image paste handler with blob URLs not found'
        )

    def test_inline_img_css(self):
        """Tripwire 4: CSS has .composer-inline-img class."""
        for css_path in [
            os.path.join(ROOT, 'js', 'components', 'composer.css'),
            os.path.join(ROOT, 'styles', 'composer.css'),
        ]:
            if os.path.isfile(css_path):
                content = open(css_path, encoding='utf-8').read()
                if '.composer-inline-img' in content:
                    return
        assert False, '.composer-inline-img CSS class not found'

    def test_old_paste_handler_removed(self):
        """Tripwire 5: poll-history.js no longer has the old paste handler."""
        # pollhistmono (2026-09-25): the code sits behind the entry file too.
        base = os.path.join(ROOT, 'js', 'components')
        folder = os.path.join(base, 'poll-history')
        paths = [os.path.join(base, 'poll-history.js')] + [
            os.path.join(folder, name) for name in sorted(os.listdir(folder)) if name.endswith('.js')]
        assert len(paths) > 1, 'no modules found behind poll-history.js'
        for path in paths:
            content = open(path, encoding='utf-8').read()
            assert 'processImageFile' not in content, (
                'Old processImageFile handler still in ' + os.path.basename(path)
            )
