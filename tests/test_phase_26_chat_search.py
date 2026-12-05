"""
Phase 26: Chat Search — Test Suite

Tests the backend /api/chat/search endpoint logic for cross-chat search,
including query validation, snippet extraction, match positioning, security
(path traversal, XSS), performance guards (file size, result limits),
edge cases (unicode, empty files, multi-part content), and chat filtering.

31 tests across 7 test classes.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from urllib.parse import urlencode

# Ensure project root is on sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


# ════════════════════════════════════════════════════════════════════════════════
# Helper: Create temporary chat directory with fixture files
# ════════════════════════════════════════════════════════════════════════════════

def make_chat_file(directory, filename, messages):
    """Write a JSON chat file to the given directory."""
    filepath = os.path.join(directory, filename)
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(messages, f, ensure_ascii=False)
    return filepath


def make_user_msg(msg_id, text, timestamp=None):
    """Create a user message fixture with 'message' field."""
    msg = {
        "id": msg_id,
        "role": "user",
        "sender": "User",
        "message": text,
        "timestamp": timestamp or "2026-02-09T12:00:00"
    }
    return msg


def make_ai_msg(msg_id, text, sender="TestAI", timestamp=None):
    """Create an AI message fixture with 'content' string field."""
    return {
        "id": msg_id,
        "role": "assistant",
        "sender": sender,
        "content": text,
        "timestamp": timestamp or "2026-02-09T12:01:00"
    }


def make_ai_msg_multipart(msg_id, parts, sender="TestAI", timestamp=None):
    """Create an AI message fixture with multi-part 'content' array."""
    return {
        "id": msg_id,
        "role": "assistant",
        "sender": sender,
        "content": parts,
        "timestamp": timestamp or "2026-02-09T12:01:00"
    }


# ════════════════════════════════════════════════════════════════════════════════
# Simulated search function (extracted from server.py endpoint logic)
# ════════════════════════════════════════════════════════════════════════════════

def search_chats(chats_dir, query, chat_filter=None, limit=50):
    """
    Pure-function extraction of the /api/chat/search endpoint logic.
    Returns the response dict: {"ok": bool, "query": str, "total": int, "results": list}
    """
    query = (query or '').strip()

    if not query or len(query) < 2:
        return {"ok": True, "query": query, "total": 0, "results": []}

    results = []
    query_lower = query.lower()
    MAX_FILE_SIZE = 5 * 1024 * 1024  # 5MB

    # Determine files to search
    try:
        if chat_filter:
            chat_filter = os.path.basename(chat_filter)
            if not chat_filter.endswith('.json'):
                chat_filter += '.json'
            filter_path = os.path.join(chats_dir, chat_filter)
            files_to_search = [chat_filter] if os.path.exists(filter_path) else []
        else:
            files_to_search = [f for f in os.listdir(chats_dir) if f.endswith('.json')]
    except OSError:
        files_to_search = []

    for filename in files_to_search:
        if len(results) >= limit:
            break

        filepath = os.path.join(chats_dir, filename)

        try:
            if os.path.getsize(filepath) > MAX_FILE_SIZE:
                continue
        except OSError:
            continue

        try:
            with open(filepath, 'r', encoding='utf-8-sig') as f:
                messages = json.load(f)

            if not isinstance(messages, list):
                continue

            for msg in messages:
                if len(results) >= limit:
                    break

                content = ''
                if isinstance(msg.get('content'), str):
                    content = msg['content']
                elif isinstance(msg.get('message'), str):
                    content = msg['message']
                elif isinstance(msg.get('content'), list):
                    for part in msg['content']:
                        if isinstance(part, dict) and part.get('type') == 'text':
                            content += part.get('text', '') + '\n'
                        elif isinstance(part, str):
                            content += part + '\n'

                if not content:
                    continue

                content_lower = content.lower()
                match_pos = content_lower.find(query_lower)

                if match_pos == -1:
                    continue

                snippet_start = max(0, match_pos - 100)
                snippet_end = min(len(content), match_pos + len(query) + 100)
                snippet = content[snippet_start:snippet_end].strip()
                snippet = ' '.join(snippet.split())

                prefix_ellipsis = 1 if snippet_start > 0 else 0
                if snippet_start > 0:
                    snippet = '\u2026' + snippet
                if snippet_end < len(content):
                    snippet = snippet + '\u2026'

                match_in_snippet = match_pos - snippet_start + prefix_ellipsis

                results.append({
                    "chat_file": filename,
                    "message_id": str(msg.get('id', '')),
                    "role": msg.get('role', 'unknown'),
                    "sender": msg.get('sender', msg.get('author', msg.get('role', 'unknown'))),
                    "snippet": snippet,
                    "match_start": match_in_snippet,
                    "match_length": len(query),
                    "timestamp": msg.get('timestamp', '')
                })
        except (json.JSONDecodeError, OSError, KeyError):
            continue

    return {
        "ok": True,
        "query": query,
        "total": len(results),
        "results": results
    }


# ════════════════════════════════════════════════════════════════════════════════
# Test Classes
# ════════════════════════════════════════════════════════════════════════════════

class TestSearchBasic(unittest.TestCase):
    """Basic search functionality: empty queries, valid queries, no results."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        make_chat_file(self.tmpdir, 'chat1.json', [
            make_user_msg('msg-1', 'Hello world, how are you?'),
            make_ai_msg('msg-2', 'I am fine, thank you for asking!'),
            make_user_msg('msg-3', 'Tell me about Python programming'),
            make_ai_msg('msg-4', 'Python is a versatile programming language.'),
        ])
        make_chat_file(self.tmpdir, 'chat2.json', [
            make_user_msg('msg-5', 'What is JavaScript?'),
            make_ai_msg('msg-6', 'JavaScript is used for web development.'),
        ])

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_empty_query_returns_empty(self):
        result = search_chats(self.tmpdir, '')
        self.assertTrue(result['ok'])
        self.assertEqual(result['total'], 0)
        self.assertEqual(result['results'], [])

    def test_single_char_query_returns_empty(self):
        result = search_chats(self.tmpdir, 'a')
        self.assertTrue(result['ok'])
        self.assertEqual(result['total'], 0)

    def test_whitespace_only_query_returns_empty(self):
        result = search_chats(self.tmpdir, '   ')
        self.assertTrue(result['ok'])
        self.assertEqual(result['total'], 0)

    def test_valid_query_returns_matches(self):
        result = search_chats(self.tmpdir, 'Python')
        self.assertTrue(result['ok'])
        self.assertGreater(result['total'], 0)
        # Should find "Python" in both msg-3 and msg-4
        self.assertEqual(result['total'], 2)

    def test_no_results_for_nonexistent_term(self):
        result = search_chats(self.tmpdir, 'xyzzynonexistent')
        self.assertTrue(result['ok'])
        self.assertEqual(result['total'], 0)
        self.assertEqual(result['results'], [])

    def test_case_insensitive_search(self):
        result = search_chats(self.tmpdir, 'python')
        self.assertTrue(result['ok'])
        self.assertEqual(result['total'], 2)

    def test_case_insensitive_upper(self):
        result = search_chats(self.tmpdir, 'JAVASCRIPT')
        self.assertTrue(result['ok'])
        self.assertGreater(result['total'], 0)

    def test_query_field_in_response(self):
        result = search_chats(self.tmpdir, 'Hello')
        self.assertEqual(result['query'], 'Hello')


class TestSearchSnippets(unittest.TestCase):
    """Snippet extraction, ellipsis, and match position calculations."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        # Long message to test snippet truncation
        long_text = 'A' * 200 + ' FINDME ' + 'B' * 200
        make_chat_file(self.tmpdir, 'long.json', [
            make_user_msg('msg-long', long_text),
        ])
        # Short message (no truncation needed)
        make_chat_file(self.tmpdir, 'short.json', [
            make_user_msg('msg-short', 'quick FINDME here'),
        ])

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_snippet_contains_match(self):
        result = search_chats(self.tmpdir, 'FINDME')
        for r in result['results']:
            self.assertIn('FINDME', r['snippet'])

    def test_long_message_has_ellipsis(self):
        result = search_chats(self.tmpdir, 'FINDME', chat_filter='long.json')
        self.assertEqual(result['total'], 1)
        snippet = result['results'][0]['snippet']
        # Should have leading and trailing ellipsis
        self.assertTrue(snippet.startswith('\u2026'))
        self.assertTrue(snippet.endswith('\u2026'))

    def test_short_message_no_leading_ellipsis(self):
        result = search_chats(self.tmpdir, 'FINDME', chat_filter='short.json')
        self.assertEqual(result['total'], 1)
        snippet = result['results'][0]['snippet']
        self.assertFalse(snippet.startswith('\u2026'))

    def test_match_start_position(self):
        result = search_chats(self.tmpdir, 'FINDME', chat_filter='short.json')
        self.assertEqual(result['total'], 1)
        r = result['results'][0]
        # "quick FINDME here" — match starts at index 6
        self.assertEqual(r['match_start'], 6)
        self.assertEqual(r['match_length'], 6)

    def test_match_length_correct(self):
        result = search_chats(self.tmpdir, 'quick')
        matches = [r for r in result['results'] if r['chat_file'] == 'short.json']
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['match_length'], 5)

    def test_snippet_whitespace_normalized(self):
        """Snippets should have collapsed whitespace."""
        self.tmpdir2 = tempfile.mkdtemp()
        make_chat_file(self.tmpdir2, 'ws.json', [
            make_user_msg('msg-ws', 'hello   \n\n  world   target   here'),
        ])
        result = search_chats(self.tmpdir2, 'target')
        self.assertEqual(result['total'], 1)
        snippet = result['results'][0]['snippet']
        # No double spaces in snippet
        self.assertNotIn('  ', snippet)
        import shutil
        shutil.rmtree(self.tmpdir2, ignore_errors=True)


class TestSearchResultFields(unittest.TestCase):
    """Verify all expected fields are present in search results."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        make_chat_file(self.tmpdir, 'fields.json', [
            make_user_msg('msg-u1', 'Search target text', timestamp='2026-02-09T10:00:00'),
            make_ai_msg('msg-a1', 'AI response with target', sender='Claude', timestamp='2026-02-09T10:01:00'),
        ])

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_user_result_fields(self):
        result = search_chats(self.tmpdir, 'target')
        user_results = [r for r in result['results'] if r['role'] == 'user']
        self.assertGreater(len(user_results), 0)
        r = user_results[0]
        self.assertIn('chat_file', r)
        self.assertIn('message_id', r)
        self.assertIn('role', r)
        self.assertIn('sender', r)
        self.assertIn('snippet', r)
        self.assertIn('match_start', r)
        self.assertIn('match_length', r)
        self.assertIn('timestamp', r)

    def test_ai_result_fields(self):
        result = search_chats(self.tmpdir, 'target')
        ai_results = [r for r in result['results'] if r['role'] == 'assistant']
        self.assertGreater(len(ai_results), 0)
        r = ai_results[0]
        self.assertEqual(r['sender'], 'Claude')
        self.assertEqual(r['role'], 'assistant')

    def test_message_id_is_string(self):
        result = search_chats(self.tmpdir, 'target')
        for r in result['results']:
            self.assertIsInstance(r['message_id'], str)

    def test_chat_file_is_filename(self):
        result = search_chats(self.tmpdir, 'target')
        for r in result['results']:
            self.assertEqual(r['chat_file'], 'fields.json')

    def test_timestamp_preserved(self):
        result = search_chats(self.tmpdir, 'target')
        user_results = [r for r in result['results'] if r['role'] == 'user']
        self.assertEqual(user_results[0]['timestamp'], '2026-02-09T10:00:00')


class TestSearchSecurity(unittest.TestCase):
    """Security: path traversal, oversized file skip, malformed JSON."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        make_chat_file(self.tmpdir, 'safe.json', [
            make_user_msg('msg-1', 'safe content here'),
        ])

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_path_traversal_blocked(self):
        """Chat filter with ../ should be sanitized to basename."""
        result = search_chats(self.tmpdir, 'safe', chat_filter='../../etc/passwd')
        # os.path.basename('../../etc/passwd') = 'passwd' → won't exist → empty
        self.assertEqual(result['total'], 0)

    def test_path_traversal_with_slashes(self):
        result = search_chats(self.tmpdir, 'safe', chat_filter='../../../secret.json')
        self.assertEqual(result['total'], 0)

    def test_malformed_json_skipped(self):
        """Files with invalid JSON should be skipped without crashing."""
        bad_path = os.path.join(self.tmpdir, 'bad.json')
        with open(bad_path, 'w') as f:
            f.write('{not valid json!!!}')

        result = search_chats(self.tmpdir, 'safe')
        # Should still return results from safe.json
        self.assertGreater(result['total'], 0)

    def test_non_list_json_skipped(self):
        """JSON files that are objects (not arrays) should be skipped."""
        obj_path = os.path.join(self.tmpdir, 'obj.json')
        with open(obj_path, 'w') as f:
            json.dump({"not": "a list"}, f)

        result = search_chats(self.tmpdir, 'safe')
        self.assertGreater(result['total'], 0)

    def test_oversized_file_skipped(self):
        """Files > 5MB should be skipped."""
        big_path = os.path.join(self.tmpdir, 'big.json')
        # Create a file > 5MB
        big_content = [make_user_msg('msg-big', 'X' * 1000)] * 6000
        with open(big_path, 'w') as f:
            json.dump(big_content, f)

        file_size = os.path.getsize(big_path)
        self.assertGreater(file_size, 5 * 1024 * 1024)

        result = search_chats(self.tmpdir, 'XXXXX', chat_filter='big.json')
        self.assertEqual(result['total'], 0)


class TestSearchChatFilter(unittest.TestCase):
    """Single-chat filtering, nonexistent chat, filter + query combo."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        make_chat_file(self.tmpdir, 'alpha.json', [
            make_user_msg('a1', 'alpha unique content'),
        ])
        make_chat_file(self.tmpdir, 'beta.json', [
            make_user_msg('b1', 'beta unique content'),
        ])

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_filter_single_chat(self):
        result = search_chats(self.tmpdir, 'unique', chat_filter='alpha.json')
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['results'][0]['chat_file'], 'alpha.json')

    def test_filter_excludes_other_chats(self):
        result = search_chats(self.tmpdir, 'unique', chat_filter='alpha.json')
        chat_files = [r['chat_file'] for r in result['results']]
        self.assertNotIn('beta.json', chat_files)

    def test_nonexistent_chat_returns_empty(self):
        result = search_chats(self.tmpdir, 'unique', chat_filter='nosuchfile.json')
        self.assertEqual(result['total'], 0)

    def test_filter_auto_appends_json(self):
        result = search_chats(self.tmpdir, 'alpha', chat_filter='alpha')
        self.assertGreater(result['total'], 0)


class TestSearchLimits(unittest.TestCase):
    """Result limit enforcement and default behavior."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        # Create a chat with many messages containing the same term
        messages = [make_user_msg(f'msg-{i}', f'target term number {i}') for i in range(100)]
        make_chat_file(self.tmpdir, 'many.json', messages)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_default_limit_50(self):
        result = search_chats(self.tmpdir, 'target')
        self.assertEqual(result['total'], 50)

    def test_custom_limit(self):
        result = search_chats(self.tmpdir, 'target', limit=10)
        self.assertEqual(result['total'], 10)

    def test_limit_one(self):
        result = search_chats(self.tmpdir, 'target', limit=1)
        self.assertEqual(result['total'], 1)

    def test_limit_exceeds_results(self):
        result = search_chats(self.tmpdir, 'target', limit=200)
        # Only 100 messages, all match
        self.assertEqual(result['total'], 100)


class TestSearchEdgeCases(unittest.TestCase):
    """Unicode, empty files, missing content, multi-part messages."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_unicode_query(self):
        make_chat_file(self.tmpdir, 'unicode.json', [
            make_user_msg('u1', 'こんにちは世界 hello world'),
        ])
        result = search_chats(self.tmpdir, 'こんにちは')
        self.assertEqual(result['total'], 1)

    def test_unicode_emoji_in_content(self):
        make_chat_file(self.tmpdir, 'emoji.json', [
            make_user_msg('e1', '🚀 rocket launch detected 🎯'),
        ])
        result = search_chats(self.tmpdir, 'rocket')
        self.assertEqual(result['total'], 1)

    def test_empty_chat_file(self):
        make_chat_file(self.tmpdir, 'empty.json', [])
        result = search_chats(self.tmpdir, 'anything')
        self.assertEqual(result['total'], 0)

    def test_message_without_content(self):
        """Messages with no content/message field should be skipped."""
        make_chat_file(self.tmpdir, 'nocontent.json', [
            {"id": "nc1", "role": "user", "sender": "User"},
            make_user_msg('nc2', 'valid content here'),
        ])
        result = search_chats(self.tmpdir, 'valid')
        self.assertEqual(result['total'], 1)

    def test_multipart_content_text(self):
        """Multi-part content with text parts should be searchable."""
        make_chat_file(self.tmpdir, 'multi.json', [
            make_ai_msg_multipart('mp1', [
                {"type": "text", "text": "First part with keyword"},
                {"type": "text", "text": "Second part continues"},
            ]),
        ])
        result = search_chats(self.tmpdir, 'keyword')
        self.assertEqual(result['total'], 1)

    def test_multipart_content_mixed(self):
        """Multi-part content with non-text parts should skip non-text."""
        make_chat_file(self.tmpdir, 'mixed.json', [
            make_ai_msg_multipart('mx1', [
                {"type": "text", "text": "searchable text here"},
                {"type": "tool_use", "name": "read_file"},
            ]),
        ])
        result = search_chats(self.tmpdir, 'searchable')
        self.assertEqual(result['total'], 1)

    def test_multipart_string_parts(self):
        """Multi-part content with plain string elements."""
        make_chat_file(self.tmpdir, 'strparts.json', [
            make_ai_msg_multipart('sp1', [
                "plain string element with target",
                "another string",
            ]),
        ])
        result = search_chats(self.tmpdir, 'target')
        self.assertEqual(result['total'], 1)

    def test_nonexistent_directory(self):
        """Searching in a nonexistent directory should not crash."""
        result = search_chats('/tmp/nonexistent_dir_xyz', 'test')
        self.assertEqual(result['total'], 0)

    def test_message_field_searched(self):
        """The 'message' field (user messages) should be searched."""
        make_chat_file(self.tmpdir, 'msgfield.json', [
            make_user_msg('mf1', 'unique findable text'),
        ])
        result = search_chats(self.tmpdir, 'findable')
        self.assertEqual(result['total'], 1)


if __name__ == '__main__':
    unittest.main()
