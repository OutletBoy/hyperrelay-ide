"""
Phase 20: Role Editor + Injection Management — Test Suite

Tests:
- Role schema (locked/enabled fields, backward compatibility)
- Lock enforcement (update/delete rejection for locked roles)
- Prompt CRUD (read/write, path traversal, locked rejection)
- Audit trail (logging, rotation, API)
- role_write tool (approval gating, validation, locked rejection)
- Role enable/disable
- Injection policy schema
- Slug validation
"""

import json
import os
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch, MagicMock

# Ensure project root is importable
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.agent_manager import (
    AgentManager,
    LOCKED_ROLES,
    ROLE_ID_PATTERN,
    MAX_SYSTEM_INSTRUCTION_LENGTH,
    MAX_ROLE_AUDIT_ENTRIES,
)


class _RoleTestBase(unittest.TestCase):
    """Base class that sets up a temp relay directory with roles.json and prompts/."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.relay_dir = self.tmp_dir

        # Create prompts directory
        self.prompts_dir = os.path.join(self.relay_dir, 'prompts')
        os.makedirs(self.prompts_dir, exist_ok=True)

        # Write a minimal roles.json
        self.roles_json = {
            "default": {
                "name": "PenPal (Default)",
                "description": "Your main coding partner.",
                "prompt_file": "default.md",
                "icon": "fa-user-astronaut",
                "color": "text-purple-400"
            },
            "raw_mode": {
                "name": "Raw Model (Role Off)",
                "description": "No personality injection.",
                "prompt_file": "raw.md",
                "icon": "fa-cube",
                "color": "text-gray-500"
            },
            "architect": {
                "name": "The Architect",
                "description": "System Design.",
                "prompt_file": "architect.md",
                "icon": "fa-sitemap",
                "color": "text-blue-500"
            }
        }
        with open(os.path.join(self.relay_dir, 'roles.json'), 'w') as f:
            json.dump(self.roles_json, f)

        # Write minimal prompt files
        for fname in ['default.md', 'raw.md', 'architect.md']:
            with open(os.path.join(self.prompts_dir, fname), 'w') as f:
                f.write(f"# {fname} prompt content\nThis is the prompt for {fname}.")

        # Write a minimal roster.json
        roster = {
            "active_agent_id": "test-agent",
            "active_role_id": "default",
            "agents": [{
                "id": "test-agent",
                "name": "Test Agent",
                "provider": "openai",
                "model": "gpt-4",
                "api_key": "sk-test",
                "role_id": "default",
                "parameters": {}
            }]
        }
        with open(os.path.join(self.relay_dir, 'roster.json'), 'w') as f:
            json.dump(roster, f)

        self.manager = AgentManager(self.relay_dir)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)


# ================================================================
# 1. TestRoleSchema — Schema fields and backward compatibility
# ================================================================

class TestRoleSchema(_RoleTestBase):

    def test_locked_roles_have_locked_true_after_load(self):
        """Invariant A: default and raw_mode must always have locked=True after load."""
        for role_id in LOCKED_ROLES:
            role = self.manager.get_role(role_id)
            self.assertIsNotNone(role, f"Role '{role_id}' should exist")
            self.assertTrue(role.get('locked'), f"Role '{role_id}' should be locked")

    def test_non_locked_roles_default_to_unlocked(self):
        """Non-protected roles should default to locked=False."""
        role = self.manager.get_role('architect')
        self.assertFalse(role.get('locked', False))

    def test_enabled_defaults_to_true(self):
        """Roles without explicit enabled field should default to True."""
        roles = self.manager.list_roles()
        for role in roles:
            # All our test roles have no explicit enabled field → should be True
            self.assertTrue(role['enabled'], f"Role '{role['id']}' should default to enabled")

    def test_list_roles_includes_locked_and_enabled(self):
        """list_roles() output includes locked and enabled fields."""
        roles = self.manager.list_roles()
        for role in roles:
            self.assertIn('locked', role)
            self.assertIn('enabled', role)

    def test_backward_compatible_loading(self):
        """Existing roles.json without locked/enabled fields loads correctly."""
        # Re-read the file — our setUp roles don't have locked/enabled
        # but the manager should add locked=True for protected roles
        self.assertTrue(self.manager._roles['default'].get('locked'))
        self.assertTrue(self.manager._roles['raw_mode'].get('locked'))
        # architect should not have locked set to True
        self.assertFalse(self.manager._roles['architect'].get('locked', False))


# ================================================================
# 2. TestLockEnforcement — Server-enforced immutability
# ================================================================

class TestLockEnforcement(_RoleTestBase):

    def test_update_default_rejected(self):
        """Cannot update the default role."""
        success, msg = self.manager.update_role('default', {'name': 'Hacked'})
        self.assertFalse(success)
        self.assertIn('locked', msg.lower())

    def test_update_raw_mode_rejected(self):
        """Cannot update the raw_mode role."""
        success, msg = self.manager.update_role('raw_mode', {'name': 'Hacked'})
        self.assertFalse(success)
        self.assertIn('locked', msg.lower())

    def test_delete_default_rejected(self):
        """Cannot delete the default role."""
        success, msg = self.manager.delete_role('default')
        self.assertFalse(success)
        self.assertIn('locked', msg.lower())

    def test_delete_raw_mode_rejected(self):
        """Cannot delete the raw_mode role."""
        success, msg = self.manager.delete_role('raw_mode')
        self.assertFalse(success)
        self.assertIn('locked', msg.lower())

    def test_update_unlocked_role_succeeds(self):
        """Can update a non-locked role."""
        success, msg = self.manager.update_role('architect', {'name': 'Updated Architect'})
        self.assertTrue(success)
        self.assertEqual(self.manager.get_role('architect')['name'], 'Updated Architect')

    def test_delete_unlocked_role_succeeds(self):
        """Can delete a non-locked role."""
        success, msg = self.manager.delete_role('architect')
        self.assertTrue(success)
        self.assertIsNone(self.manager.get_role('architect'))

    def test_update_cannot_set_locked_field(self):
        """The locked field cannot be changed via update_role."""
        success, msg = self.manager.update_role('architect', {'locked': True})
        self.assertTrue(success)
        # locked should still be False — the field is stripped
        self.assertFalse(self.manager._roles['architect'].get('locked', False))

    def test_instruction_length_limit_on_update(self):
        """System instruction exceeding 50,000 chars is rejected."""
        long_instruction = 'x' * (MAX_SYSTEM_INSTRUCTION_LENGTH + 1)
        success, msg = self.manager.update_role('architect', {'system_instruction': long_instruction})
        self.assertFalse(success)
        self.assertIn('limit', msg.lower())


# ================================================================
# 3. TestPromptCRUD — Read/write prompt content
# ================================================================

class TestPromptCRUD(_RoleTestBase):

    def test_read_prompt_from_file(self):
        """Can read prompt content from a file-based role."""
        success, content, source = self.manager.get_role_prompt('default')
        self.assertTrue(success)
        self.assertIn('default.md prompt content', content)
        self.assertEqual(source, 'file')

    def test_read_prompt_from_inline(self):
        """Can read prompt from inline system_instruction."""
        # Create an inline role
        self.manager.add_role('inline-role', {
            'name': 'Inline Role',
            'system_instruction': 'You are a test assistant.'
        })
        success, content, source = self.manager.get_role_prompt('inline-role')
        self.assertTrue(success)
        self.assertEqual(content, 'You are a test assistant.')
        self.assertEqual(source, 'inline')

    def test_read_prompt_not_found(self):
        """Reading prompt for non-existent role returns not_found."""
        success, content, source = self.manager.get_role_prompt('nonexistent')
        self.assertFalse(success)
        self.assertEqual(source, 'not_found')

    def test_write_prompt_to_file(self):
        """Can write prompt content to a file-based role (atomic)."""
        success, msg = self.manager.save_role_prompt('architect', 'New architect prompt content')
        self.assertTrue(success)
        # Verify the file was updated
        with open(os.path.join(self.prompts_dir, 'architect.md'), 'r') as f:
            self.assertEqual(f.read(), 'New architect prompt content')

    def test_write_prompt_locked_rejected(self):
        """Cannot write prompt for locked roles."""
        success, msg = self.manager.save_role_prompt('default', 'Hacked prompt')
        self.assertFalse(success)
        self.assertIn('locked', msg.lower())

    def test_path_traversal_rejected(self):
        """Path traversal in prompt_file is rejected."""
        # Manually set a malicious prompt_file
        self.manager._roles['architect']['prompt_file'] = '../../etc/passwd'
        self.manager._save_roles()
        success, content, source = self.manager.get_role_prompt('architect')
        self.assertFalse(success)
        self.assertEqual(source, 'invalid_path')


# ================================================================
# 4. TestAuditTrail — Audit logging and rotation
# ================================================================

class TestAuditTrail(_RoleTestBase):

    def test_create_role_logs_audit(self):
        """Creating a role produces an audit entry."""
        self.manager.add_role('new-role', {'name': 'New Role'})
        entries = self.manager.get_role_audit()
        self.assertTrue(len(entries) > 0)
        self.assertEqual(entries[0]['action'], 'create')
        self.assertEqual(entries[0]['role_id'], 'new-role')

    def test_update_role_logs_audit_with_before_after(self):
        """Updating a role produces an audit entry with before/after."""
        self.manager.update_role('architect', {'name': 'New Name'})
        entries = self.manager.get_role_audit()
        self.assertTrue(len(entries) > 0)
        self.assertEqual(entries[0]['action'], 'update')
        self.assertIn('before', entries[0])
        self.assertIn('after', entries[0])

    def test_delete_role_logs_audit(self):
        """Deleting a role produces an audit entry."""
        self.manager.delete_role('architect')
        entries = self.manager.get_role_audit()
        self.assertTrue(len(entries) > 0)
        self.assertEqual(entries[0]['action'], 'delete')

    def test_prompt_update_logs_audit(self):
        """Saving a prompt produces an audit entry."""
        self.manager.save_role_prompt('architect', 'Updated prompt')
        entries = self.manager.get_role_audit()
        self.assertTrue(len(entries) > 0)
        self.assertEqual(entries[0]['action'], 'prompt_update')

    def test_audit_rotation(self):
        """Audit log rotates at MAX_ROLE_AUDIT_ENTRIES."""
        # Write more entries than the limit
        for i in range(MAX_ROLE_AUDIT_ENTRIES + 10):
            self.manager._append_role_audit('test', f'role-{i}')
        
        # Count lines in the file
        with open(self.manager.role_audit_path, 'r') as f:
            lines = [l for l in f if l.strip()]
        self.assertLessEqual(len(lines), MAX_ROLE_AUDIT_ENTRIES)

    def test_audit_newest_first(self):
        """get_role_audit returns entries newest first."""
        self.manager.add_role('first-role', {'name': 'First'})
        self.manager.add_role('second-role', {'name': 'Second'})
        entries = self.manager.get_role_audit()
        self.assertEqual(entries[0]['role_id'], 'second-role')
        self.assertEqual(entries[1]['role_id'], 'first-role')


# ================================================================
# 5. TestRoleWriteTool — AI tool validation
# ================================================================

class TestRoleWriteTool(unittest.TestCase):

    def test_role_write_in_always_approval_tools(self):
        """role_write must be in ALWAYS_APPROVAL_TOOLS."""
        from server.engine.loop import AgentLoop
        self.assertIn('role_write', AgentLoop.ALWAYS_APPROVAL_TOOLS)

    def test_role_write_in_high_risk_tools(self):
        """role_write must be in HIGH_RISK_TOOLS."""
        from server.engine.loop import AgentLoop
        self.assertIn('role_write', AgentLoop.HIGH_RISK_TOOLS)

    def test_role_write_in_tool_types(self):
        """role_write must be registered in TOOL_TYPES."""
        from server.engine.tools import ToolExecutor, ToolType
        self.assertIn('role_write', ToolExecutor.TOOL_TYPES)
        self.assertEqual(ToolExecutor.TOOL_TYPES['role_write'], ToolType.CONTROL)

    def test_role_write_tool_schema_exists(self):
        """role_write tool schema must exist in HYPERRELAY_TOOLS."""
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tool_names = [t['name'] for t in HYPERRELAY_TOOLS]
        self.assertIn('role_write', tool_names)

    def test_role_write_schema_has_required_fields(self):
        """role_write tool schema must have the required parameter fields."""
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        role_tool = next(t for t in HYPERRELAY_TOOLS if t['name'] == 'role_write')
        props = role_tool['parameters']['properties']
        self.assertIn('action', props)
        self.assertIn('role_id', props)
        self.assertIn('name', props)
        self.assertIn('system_instruction', props)
        self.assertIn('reason', props)

    def test_locked_role_id_constant(self):
        """LOCKED_ROLES must contain default and raw_mode."""
        self.assertIn('default', LOCKED_ROLES)
        self.assertIn('raw_mode', LOCKED_ROLES)


# ================================================================
# 6. TestRoleEnabled — Enable/disable functionality
# ================================================================

class TestRoleEnabled(_RoleTestBase):

    def test_disable_role(self):
        """Can disable a non-locked role."""
        success, msg = self.manager.update_role('architect', {'enabled': False})
        self.assertTrue(success)
        self.assertFalse(self.manager._roles['architect'].get('enabled', True))

    def test_disabled_role_excluded_from_filtered_list(self):
        """Disabled roles are excluded when include_disabled=False."""
        self.manager.update_role('architect', {'enabled': False})
        roles = self.manager.list_roles(include_disabled=False)
        role_ids = [r['id'] for r in roles]
        self.assertNotIn('architect', role_ids)

    def test_disabled_role_included_in_full_list(self):
        """Disabled roles are included when include_disabled=True."""
        self.manager.update_role('architect', {'enabled': False})
        roles = self.manager.list_roles(include_disabled=True)
        role_ids = [r['id'] for r in roles]
        self.assertIn('architect', role_ids)

    def test_cannot_disable_locked_roles(self):
        """Cannot disable locked roles."""
        success, msg = self.manager.update_role('default', {'enabled': False})
        self.assertFalse(success)
        self.assertIn('locked', msg.lower())


# ================================================================
# 7. TestSlugValidation — Role ID format validation
# ================================================================

class TestSlugValidation(_RoleTestBase):

    def test_valid_slug(self):
        """Valid slugs are accepted."""
        success, msg = self.manager.add_role('my-role', {'name': 'My Role'})
        self.assertTrue(success)

    def test_valid_slug_with_underscores(self):
        """Slugs with underscores are accepted."""
        success, msg = self.manager.add_role('my_role', {'name': 'My Role'})
        self.assertTrue(success)

    def test_valid_slug_with_numbers(self):
        """Slugs with numbers are accepted."""
        success, msg = self.manager.add_role('role123', {'name': 'Role 123'})
        self.assertTrue(success)

    def test_invalid_slug_uppercase(self):
        """Uppercase slugs are rejected."""
        success, msg = self.manager.add_role('MyRole', {'name': 'My Role'})
        self.assertFalse(success)
        self.assertIn('invalid', msg.lower())

    def test_invalid_slug_spaces(self):
        """Slugs with spaces are rejected."""
        success, msg = self.manager.add_role('my role', {'name': 'My Role'})
        self.assertFalse(success)

    def test_invalid_slug_special_chars(self):
        """Slugs with special characters are rejected."""
        success, msg = self.manager.add_role('my@role!', {'name': 'My Role'})
        self.assertFalse(success)

    def test_empty_slug_rejected(self):
        """Empty slug is rejected."""
        success, msg = self.manager.add_role('', {'name': 'My Role'})
        self.assertFalse(success)

    def test_slug_too_long(self):
        """Slugs over 64 chars are rejected."""
        long_slug = 'a' * 65
        success, msg = self.manager.add_role(long_slug, {'name': 'Too Long'})
        self.assertFalse(success)

    def test_regex_pattern_correctness(self):
        """ROLE_ID_PATTERN matches expected patterns."""
        self.assertTrue(ROLE_ID_PATTERN.match('a'))
        self.assertTrue(ROLE_ID_PATTERN.match('my-role'))
        self.assertTrue(ROLE_ID_PATTERN.match('role_123'))
        self.assertTrue(ROLE_ID_PATTERN.match('a' * 64))
        self.assertIsNone(ROLE_ID_PATTERN.match(''))
        self.assertIsNone(ROLE_ID_PATTERN.match('-starts-with-dash'))
        self.assertIsNone(ROLE_ID_PATTERN.match('A'))
        self.assertIsNone(ROLE_ID_PATTERN.match('a' * 65))


# ================================================================
# 8. TestInjectionPolicy — Customizations policy schema
# ================================================================

class TestInjectionPolicy(unittest.TestCase):

    def test_default_customizations_has_roles_policy(self):
        """Default customizations include roles section with policy."""
        from server.engine.customizations import get_default_customizations
        defaults = get_default_customizations()
        self.assertIn('roles', defaults)
        self.assertIn('policy', defaults['roles'])
        self.assertEqual(defaults['roles']['policy']['mode'], 'static')
        self.assertEqual(defaults['roles']['policy']['static_role_id'], 'default')

    def test_roles_in_valid_sections(self):
        """'roles' is in VALID_SECTIONS."""
        from server.engine.customizations import VALID_SECTIONS
        self.assertIn('roles', VALID_SECTIONS)


# ================================================================
# 9. TestAtomicWrites — Crash safety
# ================================================================

class TestAtomicWrites(_RoleTestBase):

    def test_save_roles_creates_valid_json(self):
        """After save, roles.json is valid JSON."""
        self.manager.add_role('test-atomic', {'name': 'Atomic Test'})
        with open(self.manager.roles_path, 'r') as f:
            data = json.load(f)
        self.assertIn('test-atomic', data)

    def test_save_roles_preserves_existing_roles(self):
        """Adding a new role doesn't corrupt existing roles."""
        self.manager.add_role('new-one', {'name': 'New One'})
        with open(self.manager.roles_path, 'r') as f:
            data = json.load(f)
        self.assertIn('default', data)
        self.assertIn('raw_mode', data)
        self.assertIn('architect', data)
        self.assertIn('new-one', data)

    def test_audit_file_is_valid_jsonl(self):
        """Audit log file is valid JSONL."""
        self.manager.add_role('audit-test', {'name': 'Audit Test'})
        with open(self.manager.role_audit_path, 'r') as f:
            for line in f:
                line = line.strip()
                if line:
                    entry = json.loads(line)  # Should not raise
                    self.assertIn('ts', entry)
                    self.assertIn('action', entry)


# ================================================================
# 10. TestPathSecurity — Prompt path validation
# ================================================================

class TestPathSecurity(_RoleTestBase):

    def test_normal_path_accepted(self):
        """Normal filenames are accepted."""
        self.assertTrue(self.manager._validate_prompt_path('default.md'))

    def test_dot_dot_rejected(self):
        """Parent directory traversal is rejected."""
        self.assertFalse(self.manager._validate_prompt_path('../../../etc/passwd'))

    def test_absolute_path_rejected(self):
        """Absolute paths are rejected."""
        self.assertFalse(self.manager._validate_prompt_path('/etc/passwd'))

    def test_windows_absolute_rejected(self):
        """Windows absolute paths are rejected."""
        self.assertFalse(self.manager._validate_prompt_path('C:\\Windows\\System32\\cmd.exe'))

    def test_empty_path_rejected(self):
        """Empty paths are rejected."""
        self.assertFalse(self.manager._validate_prompt_path(''))

    def test_subdirectory_path_accepted(self):
        """Paths within subdirectories of prompts/ are accepted."""
        self.assertTrue(self.manager._validate_prompt_path('custom/my-prompt.md'))


if __name__ == '__main__':
    unittest.main()
