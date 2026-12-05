# tests/test_image_injection.py
"""Phase 1.5 -- Rebuild engine image injection tripwires."""
import os
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestImageInjection:

    def test_parser_reads_image_attachments(self):
        """stream_request_parser.py references image_attachments."""
        path = os.path.join(ROOT, 'server', 'routes', 'stream_request_parser.py')
        content = open(path, encoding='utf-8').read()
        assert 'image_attachments' in content

    def test_parser_has_injection_function(self):
        """stream_request_parser.py has _inject_image_attachments."""
        path = os.path.join(ROOT, 'server', 'routes', 'stream_request_parser.py')
        content = open(path, encoding='utf-8').read()
        assert '_inject_image_attachments' in content

    def test_google_handles_image_type(self):
        """google_stream.py handles type=image blocks."""
        path = os.path.join(ROOT, 'server', 'engine_rebuild', 'google_stream.py')
        content = open(path, encoding='utf-8').read()
        assert '"image"' in content or "'image'" in content

    def test_openai_compat_handles_image_type(self):
        """openai_compat_history.py handles type=image blocks for OpenAI/DeepSeek/xAI."""
        path = os.path.join(ROOT, 'server', 'engine_rebuild', 'openai_compat_history.py')
        content = open(path, encoding='utf-8').read()
        assert 'image_url' in content

    def test_openai_compat_builds_data_url(self):
        """openai_compat_history.py constructs data: URLs from Anthropic-shape source."""
        path = os.path.join(ROOT, 'server', 'engine_rebuild', 'openai_compat_history.py')
        content = open(path, encoding='utf-8').read()
        assert 'media_type' in content

    def test_openai_compat_handles_image_source(self):
        """openai_compat_history.py reads the source dict from image blocks."""
        path = os.path.join(ROOT, 'server', 'engine_rebuild', 'openai_compat_history.py')
        content = open(path, encoding='utf-8').read()
        assert '"image"' in content or "'image'" in content
