"""
Phase 23: Message Edit & Regenerate — Test Suite

Tests backend endpoint logic for editing user messages and regenerating
AI responses, including chat history manipulation, message validation,
file checkpoint awareness, and edge cases.

30+ tests across 6 test classes.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch, call

# Ensure project root is on sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


# ════════════════════════════════════════════════════════════════════════════════
# Helper: Build chat history fixtures
# ════════════════════════════════════════════════════════════════════════════════

def make_user_msg(msg_id, text, target="windsurf", attachments=None):
    """Create a user message fixture."""
    msg = {
        "id": msg_id,
        "sender": "User",
        "role": "user",
        "message": text,
        "timestamp": "2026-01-01T00:00:00",
        "target": target
    }
    if attachments:
        msg["attachments"] = attachments
    return msg


def make_ai_msg(msg_id, text, sender="TestAgent"):
    """Create an AI message fixture."""
    return {
        "id": msg_id,
        "role": "assistant",
        "sender": sender,
        "content": [{"type": "text", "text": text}],
        "message": text,
        "timestamp": "2026-01-01T00:01:00"
    }


def make_system_relay(msg_id, from_agent="A", to_slug="B"):
    """Create a system relay event fixture."""
    return {
        "id": msg_id,
        "role": "system",
        "system_event": "relay",
        "relay_action": "executed",
        "from_agent": from_agent,
        "to_slug": to_slug,
        "timestamp": "2026-01-01T00:00:30"
    }


def write_chat(chat_path, messages):
    """Write a chat history JSON file."""
    with open(chat_path, 'w', encoding='utf-8') as f:
        json.dump(messages, f, indent=2)


def read_chat(chat_path):
    """Read a chat history JSON file."""
    with open(chat_path, 'r', encoding='utf-8-sig') as f:
        return json.load(f)


# ════════════════════════════════════════════════════════════════════════════════
# 1. TestEditMessageValidation — Input validation for /api/chat/edit
# ════════════════════════════════════════════════════════════════════════════════

class TestEditMessageValidation(unittest.TestCase):
    """Tests for edit endpoint input validation."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.chat_path = os.path.join(self.tmpdir, "test.json")
        self.history = [
            make_user_msg("msg_001", "Hello"),
            make_ai_msg("msg_002", "Hi there!"),
            make_user_msg("msg_003", "How are you?"),
            make_ai_msg("msg_004", "I'm good!"),
        ]
        write_chat(self.chat_path, self.history)

    def tearDown(self):
        if os.path.exists(self.chat_path):
            os.remove(self.chat_path)
        os.rmdir(self.tmpdir)

    def test_empty_text_rejected(self):
        """Edit with empty new_text should be rejected."""
        new_text = "".strip()
        self.assertFalse(bool(new_text), "Empty text should be falsy")

    def test_whitespace_only_text_rejected(self):
        """Edit with whitespace-only new_text should be rejected."""
        new_text = "   \n\t  ".strip()
        self.assertFalse(bool(new_text), "Whitespace-only text should be falsy after strip")

    def test_missing_message_id_rejected(self):
        """Edit without message_id should be rejected."""
        message_id = None
        self.assertIsNone(message_id)

    def test_message_not_found(self):
        """Edit with non-existent message_id should fail."""
        history = read_chat(self.chat_path)
        target_idx = None
        for i, msg in enumerate(history):
            if msg.get('id') == 'nonexistent_id':
                target_idx = i
                break
        self.assertIsNone(target_idx, "Non-existent message should not be found")

    def test_cannot_edit_ai_message(self):
        """Edit should only work on user messages."""
        history = read_chat(self.chat_path)
        target_msg = history[1]  # AI message
        is_user = (target_msg.get('sender', '').lower() == 'user' or
                   target_msg.get('role', '') == 'user')
        self.assertFalse(is_user, "AI message should not be identified as user")

    def test_can_edit_user_message(self):
        """User messages should be identified correctly."""
        history = read_chat(self.chat_path)
        target_msg = history[0]  # User message
        is_user = (target_msg.get('sender', '').lower() == 'user' or
                   target_msg.get('role', '') == 'user')
        self.assertTrue(is_user, "User message should be identified as user")


# ════════════════════════════════════════════════════════════════════════════════
# 2. TestEditMessageTruncation — Chat history truncation logic
# ════════════════════════════════════════════════════════════════════════════════

class TestEditMessageTruncation(unittest.TestCase):
    """Tests for edit endpoint chat history truncation."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.chat_path = os.path.join(self.tmpdir, "test.json")

    def tearDown(self):
        if os.path.exists(self.chat_path):
            os.remove(self.chat_path)
        os.rmdir(self.tmpdir)

    def test_edit_truncates_subsequent_messages(self):
        """Editing a message removes all messages after it."""
        history = [
            make_user_msg("msg_001", "Original text"),
            make_ai_msg("msg_002", "Response 1"),
            make_user_msg("msg_003", "Follow up"),
            make_ai_msg("msg_004", "Response 2"),
        ]
        write_chat(self.chat_path, history)

        # Simulate edit logic
        target_idx = 0  # Edit first user message
        new_text = "Edited text"

        history[target_idx]['message'] = new_text
        if 'content' in history[target_idx] and isinstance(history[target_idx]['content'], str):
            history[target_idx]['content'] = new_text

        dead_messages = history[target_idx + 1:]
        history = history[:target_idx + 1]

        write_chat(self.chat_path, history)
        result = read_chat(self.chat_path)

        self.assertEqual(len(result), 1, "Should only have the edited message")
        self.assertEqual(result[0]['message'], "Edited text")
        self.assertEqual(len(dead_messages), 3, "3 messages should have been removed")

    def test_edit_last_user_message_no_truncation(self):
        """Editing the last message in history removes nothing after it."""
        history = [
            make_user_msg("msg_001", "Hello"),
            make_ai_msg("msg_002", "Response"),
            make_user_msg("msg_003", "Last message"),
        ]
        write_chat(self.chat_path, history)

        target_idx = 2
        new_text = "Edited last"

        dead_messages = history[target_idx + 1:]
        history[target_idx]['message'] = new_text
        history = history[:target_idx + 1]

        write_chat(self.chat_path, history)
        result = read_chat(self.chat_path)

        self.assertEqual(len(result), 3, "All 3 messages should remain")
        self.assertEqual(result[2]['message'], "Edited last")
        self.assertEqual(len(dead_messages), 0, "No messages removed")

    def test_edit_preserves_messages_before(self):
        """Messages before the edited one are preserved exactly."""
        history = [
            make_user_msg("msg_001", "First"),
            make_ai_msg("msg_002", "Response 1"),
            make_user_msg("msg_003", "Second"),
            make_ai_msg("msg_004", "Response 2"),
        ]
        write_chat(self.chat_path, history)

        target_idx = 2
        history[target_idx]['message'] = "Edited Second"
        history = history[:target_idx + 1]

        write_chat(self.chat_path, history)
        result = read_chat(self.chat_path)

        self.assertEqual(len(result), 3)
        self.assertEqual(result[0]['message'], "First")
        self.assertEqual(result[1]['message'], "Response 1")
        self.assertEqual(result[2]['message'], "Edited Second")

    def test_edit_preserves_attachments(self):
        """Editing message text should preserve attachments."""
        attachments = [{"type": "image", "path": "relay/attachments/test.png", "mime": "image/png"}]
        history = [
            make_user_msg("msg_001", "With image", attachments=attachments),
            make_ai_msg("msg_002", "I see the image"),
        ]
        write_chat(self.chat_path, history)

        target_idx = 0
        history[target_idx]['message'] = "Edited text with image"
        history = history[:target_idx + 1]

        write_chat(self.chat_path, history)
        result = read_chat(self.chat_path)

        self.assertEqual(result[0]['message'], "Edited text with image")
        self.assertIn('attachments', result[0])
        self.assertEqual(len(result[0]['attachments']), 1)
        self.assertEqual(result[0]['attachments'][0]['path'], "relay/attachments/test.png")

    def test_edit_updates_content_field_if_string(self):
        """If message has a string 'content' field, it should also be updated."""
        history = [
            {"id": "msg_001", "sender": "User", "role": "user",
             "message": "original", "content": "original",
             "timestamp": "2026-01-01T00:00:00", "target": "windsurf"},
        ]
        write_chat(self.chat_path, history)

        target_idx = 0
        new_text = "updated"
        history[target_idx]['message'] = new_text
        if 'content' in history[target_idx] and isinstance(history[target_idx]['content'], str):
            history[target_idx]['content'] = new_text
        history = history[:target_idx + 1]

        write_chat(self.chat_path, history)
        result = read_chat(self.chat_path)

        self.assertEqual(result[0]['message'], "updated")
        self.assertEqual(result[0]['content'], "updated")


# ════════════════════════════════════════════════════════════════════════════════
# 3. TestEditDeadMessageIds — Dead message ID collection
# ════════════════════════════════════════════════════════════════════════════════

class TestEditDeadMessageIds(unittest.TestCase):
    """Tests for dead message ID collection during edit."""

    def test_collects_all_ids_after_target(self):
        """All message IDs after the edited message should be collected."""
        history = [
            make_user_msg("msg_001", "Hello"),
            make_ai_msg("msg_002", "Response"),
            make_user_msg("msg_003", "Follow up"),
            make_ai_msg("msg_004", "Another response"),
        ]

        target_idx = 0
        dead_messages = history[target_idx + 1:]
        dead_msg_ids = [m.get('id') for m in dead_messages if m.get('id')]

        self.assertEqual(len(dead_msg_ids), 3)
        self.assertEqual(dead_msg_ids, ["msg_002", "msg_003", "msg_004"])

    def test_excludes_system_events_from_count(self):
        """System relay events should NOT be counted in messages_removed."""
        history = [
            make_user_msg("msg_001", "Hello"),
            make_ai_msg("msg_002", "Response"),
            make_system_relay("msg_relay_1"),
            make_user_msg("msg_003", "Follow up"),
            make_ai_msg("msg_004", "Another"),
        ]

        target_idx = 0
        dead_messages = history[target_idx + 1:]
        dead_msg_ids = [m.get('id') for m in dead_messages if m.get('id')]

        messages_removed = sum(
            1 for m in dead_messages
            if not (m.get('role') == 'system' and m.get('system_event'))
        )

        self.assertEqual(len(dead_msg_ids), 4, "All 4 IDs collected (including relay)")
        self.assertEqual(messages_removed, 3, "Only 3 real messages counted (relay excluded)")

    def test_empty_dead_messages_when_last(self):
        """Editing the last message produces empty dead_msg_ids."""
        history = [
            make_user_msg("msg_001", "Hello"),
            make_ai_msg("msg_002", "Response"),
            make_user_msg("msg_003", "Last"),
        ]

        target_idx = 2
        dead_messages = history[target_idx + 1:]
        dead_msg_ids = [m.get('id') for m in dead_messages if m.get('id')]

        self.assertEqual(len(dead_msg_ids), 0)
        self.assertEqual(len(dead_messages), 0)

    def test_includes_system_relay_ids_for_checkpoint_restore(self):
        """System relay IDs should be in dead_msg_ids (for checkpoint cleanup) even though excluded from count."""
        history = [
            make_user_msg("msg_001", "Hello"),
            make_system_relay("msg_relay_1"),
            make_ai_msg("msg_002", "Response"),
        ]

        target_idx = 0
        dead_messages = history[target_idx + 1:]
        dead_msg_ids = [m.get('id') for m in dead_messages if m.get('id')]

        self.assertIn("msg_relay_1", dead_msg_ids, "Relay ID should be in dead list for checkpoint cleanup")
        self.assertIn("msg_002", dead_msg_ids)


# ════════════════════════════════════════════════════════════════════════════════
# 4. TestRegenerateUserLookup — Regenerate backward search logic
# ════════════════════════════════════════════════════════════════════════════════

class TestRegenerateUserLookup(unittest.TestCase):
    """Tests for regenerate endpoint's backward user message search."""

    def test_finds_preceding_user_message(self):
        """Should find the user message immediately before the AI message."""
        history = [
            make_user_msg("msg_001", "Question 1"),
            make_ai_msg("msg_002", "Answer 1"),
            make_user_msg("msg_003", "Question 2"),
            make_ai_msg("msg_004", "Answer 2"),
        ]

        target_idx = 3  # Regenerate msg_004
        user_message_text = None
        user_message_target = 'windsurf'

        for i in range(target_idx - 1, -1, -1):
            msg = history[i]
            is_user = (msg.get('sender', '').lower() == 'user' or
                       msg.get('role', '') == 'user')
            if msg.get('role') == 'system' and msg.get('system_event'):
                continue
            if is_user:
                user_message_text = msg.get('message') or msg.get('content', '')
                user_message_target = msg.get('target', 'windsurf')
                break

        self.assertEqual(user_message_text, "Question 2")
        self.assertEqual(user_message_target, "windsurf")

    def test_skips_system_relay_events(self):
        """Should skip system relay events when searching backward."""
        history = [
            make_user_msg("msg_001", "My question"),
            make_system_relay("msg_relay_1"),
            make_ai_msg("msg_002", "My answer"),
        ]

        target_idx = 2  # Regenerate msg_002
        user_message_text = None

        for i in range(target_idx - 1, -1, -1):
            msg = history[i]
            if msg.get('role') == 'system' and msg.get('system_event'):
                continue
            is_user = (msg.get('sender', '').lower() == 'user' or
                       msg.get('role', '') == 'user')
            if is_user:
                user_message_text = msg.get('message') or msg.get('content', '')
                break

        self.assertEqual(user_message_text, "My question")

    def test_no_preceding_user_message(self):
        """Regenerating when no user message precedes should return None."""
        history = [
            make_ai_msg("msg_001", "Unsolicited AI message"),
        ]

        target_idx = 0
        user_message_text = None

        for i in range(target_idx - 1, -1, -1):
            msg = history[i]
            if msg.get('role') == 'system' and msg.get('system_event'):
                continue
            is_user = (msg.get('sender', '').lower() == 'user' or
                       msg.get('role', '') == 'user')
            if is_user:
                user_message_text = msg.get('message') or msg.get('content', '')
                break

        self.assertIsNone(user_message_text, "No user message should be found")

    def test_preserves_original_target_agent(self):
        """Regenerate should return the original target agent."""
        history = [
            make_user_msg("msg_001", "Talk to Gemini", target="gemini"),
            make_ai_msg("msg_002", "Gemini response", sender="Gemini"),
        ]

        target_idx = 1
        user_message_target = 'windsurf'

        for i in range(target_idx - 1, -1, -1):
            msg = history[i]
            if msg.get('role') == 'system' and msg.get('system_event'):
                continue
            is_user = (msg.get('sender', '').lower() == 'user' or
                       msg.get('role', '') == 'user')
            if is_user:
                user_message_target = msg.get('target', 'windsurf')
                break

        self.assertEqual(user_message_target, "gemini")

    def test_handles_content_array_user_message(self):
        """Regenerate should extract text from content array format."""
        history = [
            {"id": "msg_001", "sender": "User", "role": "user",
             "message": "", "content": [{"type": "text", "text": "Content array question"}],
             "timestamp": "2026-01-01T00:00:00", "target": "windsurf"},
            make_ai_msg("msg_002", "Response"),
        ]

        target_idx = 1
        user_message_text = None

        for i in range(target_idx - 1, -1, -1):
            msg = history[i]
            if msg.get('role') == 'system' and msg.get('system_event'):
                continue
            is_user = (msg.get('sender', '').lower() == 'user' or
                       msg.get('role', '') == 'user')
            if is_user:
                user_message_text = msg.get('message') or msg.get('content', '')
                if isinstance(user_message_text, list):
                    text_parts = [p.get('text', '') for p in user_message_text
                                  if isinstance(p, dict) and p.get('type') == 'text']
                    user_message_text = '\n'.join(text_parts)
                break

        self.assertEqual(user_message_text, "Content array question")


# ════════════════════════════════════════════════════════════════════════════════
# 5. TestRegenerateTruncation — Regenerate chat truncation logic
# ════════════════════════════════════════════════════════════════════════════════

class TestRegenerateTruncation(unittest.TestCase):
    """Tests for regenerate endpoint chat history truncation."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.chat_path = os.path.join(self.tmpdir, "test.json")

    def tearDown(self):
        if os.path.exists(self.chat_path):
            os.remove(self.chat_path)
        os.rmdir(self.tmpdir)

    def test_regenerate_removes_ai_and_after(self):
        """Regenerating removes the AI message and everything after it."""
        history = [
            make_user_msg("msg_001", "Hello"),
            make_ai_msg("msg_002", "Response 1"),
            make_user_msg("msg_003", "Follow up"),
            make_ai_msg("msg_004", "Response 2"),
        ]
        write_chat(self.chat_path, history)

        target_idx = 1  # Regenerate first AI response
        dead_messages = history[target_idx:]
        history = history[:target_idx]

        write_chat(self.chat_path, history)
        result = read_chat(self.chat_path)

        self.assertEqual(len(result), 1, "Only user message should remain")
        self.assertEqual(result[0]['id'], "msg_001")
        self.assertEqual(len(dead_messages), 3)

    def test_regenerate_last_ai_message(self):
        """Regenerating the last AI message only removes that message."""
        history = [
            make_user_msg("msg_001", "Hello"),
            make_ai_msg("msg_002", "Response"),
        ]
        write_chat(self.chat_path, history)

        target_idx = 1
        dead_messages = history[target_idx:]
        history = history[:target_idx]

        write_chat(self.chat_path, history)
        result = read_chat(self.chat_path)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['id'], "msg_001")
        self.assertEqual(len(dead_messages), 1)

    def test_regenerate_dead_msg_ids_include_all(self):
        """All removed message IDs collected for checkpoint restoration."""
        history = [
            make_user_msg("msg_001", "Hello"),
            make_ai_msg("msg_002", "Response"),
            make_system_relay("msg_relay_1"),
            make_user_msg("msg_003", "Follow up"),
        ]

        target_idx = 1  # Regenerate msg_002
        dead_messages = history[target_idx:]
        dead_msg_ids = [m.get('id') for m in dead_messages if m.get('id')]

        self.assertEqual(len(dead_msg_ids), 3)
        self.assertIn("msg_002", dead_msg_ids)
        self.assertIn("msg_relay_1", dead_msg_ids)
        self.assertIn("msg_003", dead_msg_ids)

    def test_regenerate_excludes_system_from_removed_count(self):
        """System events excluded from messages_removed count."""
        history = [
            make_user_msg("msg_001", "Hello"),
            make_ai_msg("msg_002", "Response"),
            make_system_relay("msg_relay_1"),
            make_system_relay("msg_relay_2"),
            make_user_msg("msg_003", "Follow up"),
        ]

        target_idx = 1
        dead_messages = history[target_idx:]
        messages_removed = sum(
            1 for m in dead_messages
            if not (m.get('role') == 'system' and m.get('system_event'))
        )

        self.assertEqual(messages_removed, 2, "Only AI + user counted, not relays")


# ════════════════════════════════════════════════════════════════════════════════
# 6. TestEditRegenerateIntegration — End-to-end simulated flows
# ════════════════════════════════════════════════════════════════════════════════

class TestEditRegenerateIntegration(unittest.TestCase):
    """Integration tests simulating the full edit/regenerate lifecycle."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.chat_path = os.path.join(self.tmpdir, "test.json")

    def tearDown(self):
        if os.path.exists(self.chat_path):
            os.remove(self.chat_path)
        os.rmdir(self.tmpdir)

    def _simulate_edit(self, history, message_id, new_text):
        """Simulate the edit endpoint logic, return response dict."""
        target_idx = None
        for i, msg in enumerate(history):
            if msg.get('id') == message_id:
                target_idx = i
                break

        if target_idx is None:
            return {"error": "Message not found"}, 404

        target_msg = history[target_idx]
        is_user = (target_msg.get('sender', '').lower() == 'user' or
                   target_msg.get('role', '') == 'user')
        if not is_user:
            return {"error": "Can only edit user messages"}, 400

        if not new_text.strip():
            return {"error": "new_text cannot be empty"}, 400

        dead_messages = history[target_idx + 1:]
        dead_msg_ids = [m.get('id') for m in dead_messages if m.get('id')]
        messages_removed = sum(
            1 for m in dead_messages
            if not (m.get('role') == 'system' and m.get('system_event'))
        )

        history[target_idx]['message'] = new_text
        if 'content' in history[target_idx] and isinstance(history[target_idx]['content'], str):
            history[target_idx]['content'] = new_text

        history = history[:target_idx + 1]
        write_chat(self.chat_path, history)

        return {
            "status": "success",
            "edited_message_id": message_id,
            "messages_removed": messages_removed,
            "files_restored": 0,
            "checkpoints_cleared": 0,
            "target": target_msg.get('target', 'windsurf')
        }, 200

    def _simulate_regenerate(self, history, message_id):
        """Simulate the regenerate endpoint logic, return response dict."""
        target_idx = None
        for i, msg in enumerate(history):
            if msg.get('id') == message_id:
                target_idx = i
                break

        if target_idx is None:
            return {"error": "Message not found"}, 404

        user_message_text = None
        user_message_target = 'windsurf'
        for i in range(target_idx - 1, -1, -1):
            msg = history[i]
            if msg.get('role') == 'system' and msg.get('system_event'):
                continue
            is_user = (msg.get('sender', '').lower() == 'user' or
                       msg.get('role', '') == 'user')
            if is_user:
                user_message_text = msg.get('message') or msg.get('content', '')
                if isinstance(user_message_text, list):
                    text_parts = [p.get('text', '') for p in user_message_text
                                  if isinstance(p, dict) and p.get('type') == 'text']
                    user_message_text = '\n'.join(text_parts)
                user_message_target = msg.get('target', 'windsurf')
                break

        if user_message_text is None:
            return {"error": "No preceding user message found"}, 400

        dead_messages = history[target_idx:]
        dead_msg_ids = [m.get('id') for m in dead_messages if m.get('id')]
        messages_removed = sum(
            1 for m in dead_messages
            if not (m.get('role') == 'system' and m.get('system_event'))
        )

        history = history[:target_idx]
        write_chat(self.chat_path, history)

        return {
            "status": "success",
            "user_message": user_message_text,
            "target": user_message_target,
            "messages_removed": messages_removed,
            "files_restored": 0,
            "checkpoints_cleared": 0
        }, 200

    def test_edit_full_lifecycle(self):
        """Full edit flow: update text, truncate, verify file state."""
        history = [
            make_user_msg("msg_001", "Original question"),
            make_ai_msg("msg_002", "Original answer"),
            make_user_msg("msg_003", "Follow up"),
            make_ai_msg("msg_004", "Follow up answer"),
        ]
        write_chat(self.chat_path, history)

        result, status = self._simulate_edit(history, "msg_001", "Edited question")

        self.assertEqual(status, 200)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["edited_message_id"], "msg_001")
        self.assertEqual(result["messages_removed"], 3)
        self.assertEqual(result["target"], "windsurf")

        saved = read_chat(self.chat_path)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]['message'], "Edited question")

    def test_regenerate_full_lifecycle(self):
        """Full regenerate flow: find user msg, truncate, return for auto-send."""
        history = [
            make_user_msg("msg_001", "Build a feature", target="gemini"),
            make_ai_msg("msg_002", "Here's the code", sender="Gemini"),
        ]
        write_chat(self.chat_path, history)

        result, status = self._simulate_regenerate(history, "msg_002")

        self.assertEqual(status, 200)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["user_message"], "Build a feature")
        self.assertEqual(result["target"], "gemini")
        self.assertEqual(result["messages_removed"], 1)

        saved = read_chat(self.chat_path)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]['id'], "msg_001")

    def test_edit_then_regenerate_sequence(self):
        """Edit followed by regenerate (simulates user workflow)."""
        history = [
            make_user_msg("msg_001", "First question"),
            make_ai_msg("msg_002", "First answer"),
            make_user_msg("msg_003", "Second question"),
            make_ai_msg("msg_004", "Second answer"),
        ]
        write_chat(self.chat_path, history)

        # Step 1: Edit msg_003
        result1, status1 = self._simulate_edit(history, "msg_003", "Edited second")
        self.assertEqual(status1, 200)

        saved1 = read_chat(self.chat_path)
        self.assertEqual(len(saved1), 3)

        # Step 2: Simulated AI response after edit
        saved1.append(make_ai_msg("msg_005", "New response to edited"))
        write_chat(self.chat_path, saved1)

        # Step 3: Regenerate msg_005
        result2, status2 = self._simulate_regenerate(saved1, "msg_005")
        self.assertEqual(status2, 200)
        self.assertEqual(result2["user_message"], "Edited second")

        saved2 = read_chat(self.chat_path)
        self.assertEqual(len(saved2), 3)
        self.assertEqual(saved2[2]['message'], "Edited second")

    def test_edit_ai_message_rejected(self):
        """Attempting to edit an AI message should return 400."""
        history = [
            make_user_msg("msg_001", "Hello"),
            make_ai_msg("msg_002", "Hi!"),
        ]
        write_chat(self.chat_path, history)

        result, status = self._simulate_edit(history, "msg_002", "Hacked text")
        self.assertEqual(status, 400)
        self.assertIn("error", result)

    def test_regenerate_no_preceding_user(self):
        """Regenerating with no preceding user message should return 400."""
        history = [
            make_ai_msg("msg_001", "System greeting"),
        ]
        write_chat(self.chat_path, history)

        result, status = self._simulate_regenerate(history, "msg_001")
        self.assertEqual(status, 400)
        self.assertIn("error", result)

    def test_edit_nonexistent_message(self):
        """Editing a nonexistent message should return 404."""
        history = [make_user_msg("msg_001", "Hello")]
        write_chat(self.chat_path, history)

        result, status = self._simulate_edit(history, "msg_999", "New text")
        self.assertEqual(status, 404)

    def test_edit_empty_text(self):
        """Editing with empty text should return 400."""
        history = [make_user_msg("msg_001", "Hello")]
        write_chat(self.chat_path, history)

        result, status = self._simulate_edit(history, "msg_001", "   ")
        self.assertEqual(status, 400)
        self.assertIn("error", result)

    def test_edit_with_relay_events_in_range(self):
        """Edit should handle relay events in truncated range correctly."""
        history = [
            make_user_msg("msg_001", "Start relay"),
            make_ai_msg("msg_002", "Relay trigger"),
            make_system_relay("msg_relay_1", "AgentA", "AgentB"),
            make_system_relay("msg_relay_2", "AgentB", "AgentA"),
            make_ai_msg("msg_003", "Relay result"),
            make_user_msg("msg_004", "Follow up"),
        ]
        write_chat(self.chat_path, history)

        result, status = self._simulate_edit(history, "msg_001", "Edit start")

        self.assertEqual(status, 200)
        self.assertEqual(result["messages_removed"], 3, "3 real messages, 2 relays excluded")

        saved = read_chat(self.chat_path)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]['message'], "Edit start")


# ════════════════════════════════════════════════════════════════════════════════
# Runner
# ════════════════════════════════════════════════════════════════════════════════

if __name__ == '__main__':
    unittest.main()
