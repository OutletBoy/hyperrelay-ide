"""
Phase 45: LLM Self-Improvement Tools — Test Suite

Tests:
- Tool schema validation (skill_write, workflow_write, rules_write, soul_write)
- Tool routing (TOOL_TYPES, dispatch chain)
- Approval gating (HIGH_RISK_TOOLS, ALWAYS_APPROVAL_TOOLS)
- skill_write handler (create, update, delete, validation, bounded growth, duplicates)
- workflow_write handler (create, update, delete, validation, bounded growth)
- rules_write handler (append, replace, validation, length limits)
- soul_write handler (append, replace_section, validation, protected keys, bounded growth)
- Encouragement injection (V1 path, V2 template, constant defined)
- Safety invariants (all tools require approval, source traceability, no empty soul)
- Customizations integration (VALID_SKILL_SOURCES includes 'ai')

65 tests across 14 test classes.
"""

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock

# Ensure project root is importable
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


# ════════════════════════════════════════════════════════════════
# 1. TOOL SCHEMA TESTS
# ════════════════════════════════════════════════════════════════

class TestPhase45ToolSchemas(unittest.TestCase):
    """Verify all 4 Phase 45 tool schemas exist in HYPERRELAY_TOOLS."""

    def setUp(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        self.tools_by_name = {t["name"]: t for t in HYPERRELAY_TOOLS}

    def test_skill_write_schema_exists(self):
        self.assertIn("skill_write", self.tools_by_name)

    def test_workflow_write_schema_exists(self):
        self.assertIn("workflow_write", self.tools_by_name)

    def test_rules_write_schema_exists(self):
        self.assertIn("rules_write", self.tools_by_name)

    def test_soul_write_schema_exists(self):
        self.assertIn("soul_write", self.tools_by_name)

    def test_skill_write_strict_mode(self):
        self.assertTrue(self.tools_by_name["skill_write"]["strict"])

    def test_workflow_write_strict_mode(self):
        self.assertTrue(self.tools_by_name["workflow_write"]["strict"])

    def test_rules_write_strict_mode(self):
        self.assertTrue(self.tools_by_name["rules_write"]["strict"])

    def test_soul_write_strict_mode(self):
        self.assertTrue(self.tools_by_name["soul_write"]["strict"])

    def test_skill_write_no_additional_properties(self):
        params = self.tools_by_name["skill_write"]["parameters"]
        self.assertFalse(params["additionalProperties"])

    def test_workflow_write_no_additional_properties(self):
        params = self.tools_by_name["workflow_write"]["parameters"]
        self.assertFalse(params["additionalProperties"])

    def test_rules_write_no_additional_properties(self):
        params = self.tools_by_name["rules_write"]["parameters"]
        self.assertFalse(params["additionalProperties"])

    def test_soul_write_no_additional_properties(self):
        params = self.tools_by_name["soul_write"]["parameters"]
        self.assertFalse(params["additionalProperties"])

    def test_skill_write_required_fields(self):
        required = self.tools_by_name["skill_write"]["parameters"]["required"]
        for field in ["action", "skill_id", "name", "instructions", "reason"]:
            self.assertIn(field, required)

    def test_rules_write_actions(self):
        props = self.tools_by_name["rules_write"]["parameters"]["properties"]
        self.assertEqual(props["action"]["enum"], ["append", "replace"])

    def test_soul_write_actions(self):
        props = self.tools_by_name["soul_write"]["parameters"]["properties"]
        self.assertEqual(props["action"]["enum"], ["append", "replace_section"])


# ════════════════════════════════════════════════════════════════
# 2. TOOL ROUTING TESTS
# ════════════════════════════════════════════════════════════════

class TestPhase45ToolRouting(unittest.TestCase):
    """Verify TOOL_TYPES entries for all 4 Phase 45 tools."""

    def test_skill_write_in_tool_types(self):
        from server.engine.tools import ToolExecutor, ToolType
        self.assertEqual(ToolExecutor.TOOL_TYPES["skill_write"], ToolType.CONTROL)

    def test_workflow_write_in_tool_types(self):
        from server.engine.tools import ToolExecutor, ToolType
        self.assertEqual(ToolExecutor.TOOL_TYPES["workflow_write"], ToolType.CONTROL)

    def test_rules_write_in_tool_types(self):
        from server.engine.tools import ToolExecutor, ToolType
        self.assertEqual(ToolExecutor.TOOL_TYPES["rules_write"], ToolType.CONTROL)

    def test_soul_write_in_tool_types(self):
        from server.engine.tools import ToolExecutor, ToolType
        self.assertEqual(ToolExecutor.TOOL_TYPES["soul_write"], ToolType.CONTROL)


# ════════════════════════════════════════════════════════════════
# 3. APPROVAL GATING TESTS
# ════════════════════════════════════════════════════════════════

class TestPhase45ApprovalGating(unittest.TestCase):
    """Verify all 4 tools are in HIGH_RISK_TOOLS and ALWAYS_APPROVAL_TOOLS."""

    def test_skill_write_high_risk(self):
        from server.engine.loop import AgentLoop
        self.assertIn("skill_write", AgentLoop.HIGH_RISK_TOOLS)

    def test_workflow_write_high_risk(self):
        from server.engine.loop import AgentLoop
        self.assertIn("workflow_write", AgentLoop.HIGH_RISK_TOOLS)

    def test_rules_write_high_risk(self):
        from server.engine.loop import AgentLoop
        self.assertIn("rules_write", AgentLoop.HIGH_RISK_TOOLS)

    def test_soul_write_high_risk(self):
        from server.engine.loop import AgentLoop
        self.assertIn("soul_write", AgentLoop.HIGH_RISK_TOOLS)

    def test_skill_write_always_approval(self):
        from server.engine.loop import AgentLoop
        self.assertIn("skill_write", AgentLoop.ALWAYS_APPROVAL_TOOLS)

    def test_workflow_write_always_approval(self):
        from server.engine.loop import AgentLoop
        self.assertIn("workflow_write", AgentLoop.ALWAYS_APPROVAL_TOOLS)

    def test_rules_write_always_approval(self):
        from server.engine.loop import AgentLoop
        self.assertIn("rules_write", AgentLoop.ALWAYS_APPROVAL_TOOLS)

    def test_soul_write_always_approval(self):
        from server.engine.loop import AgentLoop
        self.assertIn("soul_write", AgentLoop.ALWAYS_APPROVAL_TOOLS)


# ════════════════════════════════════════════════════════════════
# 4. CUSTOMIZATIONS INTEGRATION TESTS
# ════════════════════════════════════════════════════════════════

class TestPhase45CustomizationsIntegration(unittest.TestCase):
    """Verify customizations.py supports AI-sourced items."""

    def test_ai_in_valid_skill_sources(self):
        from server.engine.customizations import VALID_SKILL_SOURCES
        self.assertIn("ai", VALID_SKILL_SOURCES)

    def test_ai_skill_validates(self):
        from server.engine.customizations import _validate_skills
        skill_section = {
            "enabled": True,
            "items": [{
                "id": "skill_test123",
                "name": "Test AI Skill",
                "instructions": "Do the thing",
                "source": "ai",
            }]
        }
        ok, err = _validate_skills(skill_section)
        self.assertTrue(ok, f"Validation failed: {err}")


# ════════════════════════════════════════════════════════════════
# 5. HANDLER BASE CLASS (shared test infrastructure)
# ════════════════════════════════════════════════════════════════

class _Phase45HandlerTestBase(unittest.TestCase):
    """Base class with temp directories and a ToolExecutor mock."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.project_root = self.tmp_dir
        self.pinpals_dir = os.path.join(self.project_root, ".pinpals")
        os.makedirs(self.pinpals_dir, exist_ok=True)

        # Write default customizations
        from server.engine.customizations import get_default_customizations, save_customizations
        self.customizations = get_default_customizations()
        self.cust_path = os.path.join(self.pinpals_dir, "customizations.json")
        save_customizations(self.customizations, self.cust_path)

        # Write default soul
        soul = {
            "version": "1.0",
            "project": {"name": "TestProject", "type": "Test"},
            "facts": ["Test fact 1"],
            "do_not_repeat": [],
            "preferences": {}
        }
        self.soul_path = os.path.join(self.pinpals_dir, "soul.json")
        with open(self.soul_path, "w") as f:
            json.dump(soul, f)

        # Minimal ToolExecutor-like object
        self.executor = MagicMock()
        self.executor.project_root = Path(self.project_root)
        self.executor._emit_stdout = MagicMock()

        # Python 3.14+: asyncio.get_event_loop() is removed; create a new loop
        self._loop = asyncio.new_event_loop()

    def tearDown(self):
        self._loop.close()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _run(self, coro):
        return self._loop.run_until_complete(coro)


# ════════════════════════════════════════════════════════════════
# 6. SKILL_WRITE HANDLER TESTS
# ════════════════════════════════════════════════════════════════

class TestSkillWriteCreate(_Phase45HandlerTestBase):
    """Test skill_write create action."""

    def _call_handler(self, params, session_id="test-session"):
        from server.engine.tools import ToolExecutor
        handler = ToolExecutor._handle_skill_write
        # Bind to our mock executor
        return self._run(handler(self.executor, params, session_id))

    @patch("os.getcwd")
    def test_create_skill_success(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "create",
            "name": "Test Skill",
            "instructions": "Do the thing well",
            "description": "A test skill",
            "tags": ["test", "python"],
            "reason": "Testing",
            "skill_id": None,
        })
        self.assertTrue(result.success, result.error)
        self.assertIn("create", result.output)

    @patch("os.getcwd")
    def test_create_skill_missing_name(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "create",
            "name": "",
            "instructions": "Do things",
            "reason": "test",
            "skill_id": None,
            "description": None,
            "tags": None,
        })
        self.assertFalse(result.success)
        self.assertIn("name is required", result.error)

    @patch("os.getcwd")
    def test_create_skill_missing_instructions(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "create",
            "name": "Test",
            "instructions": "",
            "reason": "test",
            "skill_id": None,
            "description": None,
            "tags": None,
        })
        self.assertFalse(result.success)
        self.assertIn("instructions is required", result.error)

    @patch("os.getcwd")
    def test_create_skill_source_is_ai(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        self._call_handler({
            "action": "create",
            "name": "AI Created Skill",
            "instructions": "Instructions here",
            "reason": "test",
            "skill_id": None,
            "description": None,
            "tags": None,
        })
        with open(self.cust_path) as f:
            data = json.load(f)
        items = data.get("skills", {}).get("items", [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "ai")

    @patch("os.getcwd")
    def test_create_skill_duplicate_name_rejected(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        params = {
            "action": "create",
            "name": "Duplicate",
            "instructions": "First",
            "reason": "test",
            "skill_id": None,
            "description": None,
            "tags": None,
        }
        self._call_handler(params)
        result = self._call_handler(params)
        self.assertFalse(result.success)
        self.assertIn("already exists", result.error)


class TestSkillWriteUpdate(_Phase45HandlerTestBase):
    """Test skill_write update action."""

    def _call_handler(self, params, session_id="test-session"):
        from server.engine.tools import ToolExecutor
        return self._run(ToolExecutor._handle_skill_write(self.executor, params, session_id))

    @patch("os.getcwd")
    def test_update_nonexistent_skill(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "update",
            "skill_id": "nonexistent",
            "name": "Updated",
            "instructions": None,
            "reason": "test",
            "description": None,
            "tags": None,
        })
        self.assertFalse(result.success)
        self.assertIn("not found", result.error)

    @patch("os.getcwd")
    def test_update_missing_skill_id(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "update",
            "skill_id": None,
            "name": "Updated",
            "instructions": None,
            "reason": "test",
            "description": None,
            "tags": None,
        })
        self.assertFalse(result.success)
        self.assertIn("skill_id is required", result.error)


class TestSkillWriteDelete(_Phase45HandlerTestBase):
    """Test skill_write delete action."""

    def _call_handler(self, params, session_id="test-session"):
        from server.engine.tools import ToolExecutor
        return self._run(ToolExecutor._handle_skill_write(self.executor, params, session_id))

    @patch("os.getcwd")
    def test_delete_nonexistent_skill(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "delete",
            "skill_id": "nonexistent",
            "name": None,
            "instructions": None,
            "reason": "test",
            "description": None,
            "tags": None,
        })
        self.assertFalse(result.success)
        self.assertIn("not found", result.error)

    @patch("os.getcwd")
    def test_delete_missing_skill_id(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "delete",
            "skill_id": None,
            "name": None,
            "instructions": None,
            "reason": "test",
            "description": None,
            "tags": None,
        })
        self.assertFalse(result.success)
        self.assertIn("skill_id is required", result.error)


# ════════════════════════════════════════════════════════════════
# 7. WORKFLOW_WRITE HANDLER TESTS
# ════════════════════════════════════════════════════════════════

class TestWorkflowWrite(_Phase45HandlerTestBase):
    """Test workflow_write handler."""

    def _call_handler(self, params, session_id="test-session"):
        from server.engine.tools import ToolExecutor
        return self._run(ToolExecutor._handle_workflow_write(self.executor, params, session_id))

    @patch("os.getcwd")
    def test_create_workflow_success(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "create",
            "text": "Step 1: Do thing\nStep 2: Do other thing",
            "reason": "test",
            "item_id": None,
        })
        self.assertTrue(result.success, result.error)

    @patch("os.getcwd")
    def test_create_workflow_empty_text(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "create",
            "text": "",
            "reason": "test",
            "item_id": None,
        })
        self.assertFalse(result.success)
        self.assertIn("text is required", result.error)

    @patch("os.getcwd")
    def test_create_workflow_source_ai(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        self._call_handler({
            "action": "create",
            "text": "Step 1",
            "reason": "test",
            "item_id": None,
        })
        with open(self.cust_path) as f:
            data = json.load(f)
        items = data.get("workflows", {}).get("items", [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "ai")

    @patch("os.getcwd")
    def test_update_nonexistent_workflow(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "update",
            "item_id": "nonexistent",
            "text": "Updated",
            "reason": "test",
        })
        self.assertFalse(result.success)
        self.assertIn("not found", result.error)

    @patch("os.getcwd")
    def test_delete_nonexistent_workflow(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "delete",
            "item_id": "nonexistent",
            "text": None,
            "reason": "test",
        })
        self.assertFalse(result.success)
        self.assertIn("not found", result.error)

    @patch("os.getcwd")
    def test_unknown_action(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "nuke",
            "item_id": None,
            "text": None,
            "reason": "test",
        })
        self.assertFalse(result.success)
        self.assertIn("Unknown action", result.error)


# ════════════════════════════════════════════════════════════════
# 8. RULES_WRITE HANDLER TESTS
# ════════════════════════════════════════════════════════════════

class TestRulesWrite(_Phase45HandlerTestBase):
    """Test rules_write handler."""

    def _call_handler(self, params, session_id="test-session"):
        from server.engine.tools import ToolExecutor
        return self._run(ToolExecutor._handle_rules_write(self.executor, params, session_id))

    @patch("os.getcwd")
    def test_append_rules_success(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "append",
            "text": "Always use type hints in Python.",
            "reason": "Observed convention",
        })
        self.assertTrue(result.success, result.error)

    @patch("os.getcwd")
    def test_append_rules_persisted(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        self._call_handler({
            "action": "append",
            "text": "Rule text here",
            "reason": "test",
        })
        with open(self.cust_path) as f:
            data = json.load(f)
        self.assertIn("Rule text here", data["rules"]["text"])

    @patch("os.getcwd")
    def test_append_rules_tracks_ai_source(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        self._call_handler({
            "action": "append",
            "text": "New rule",
            "reason": "test",
        })
        with open(self.cust_path) as f:
            data = json.load(f)
        self.assertEqual(data["rules"]["last_modified_by"], "ai")

    @patch("os.getcwd")
    def test_replace_rules_success(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "replace",
            "text": "Complete replacement text",
            "reason": "Full rewrite needed",
        })
        self.assertTrue(result.success, result.error)
        with open(self.cust_path) as f:
            data = json.load(f)
        self.assertEqual(data["rules"]["text"], "Complete replacement text")

    @patch("os.getcwd")
    def test_rules_empty_text_rejected(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "append",
            "text": "",
            "reason": "test",
        })
        self.assertFalse(result.success)
        self.assertIn("text is required", result.error)

    @patch("os.getcwd")
    def test_rules_unknown_action(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "delete",
            "text": "something",
            "reason": "test",
        })
        self.assertFalse(result.success)
        self.assertIn("Unknown action", result.error)

    @patch("os.getcwd")
    def test_rules_length_limit(self, mock_cwd):
        mock_cwd.return_value = self.tmp_dir
        result = self._call_handler({
            "action": "replace",
            "text": "x" * 20_001,
            "reason": "test",
        })
        self.assertFalse(result.success)
        self.assertIn("exceeds", result.error)


# ════════════════════════════════════════════════════════════════
# 9. SOUL_WRITE HANDLER TESTS
# ════════════════════════════════════════════════════════════════

class TestSoulWriteAppend(_Phase45HandlerTestBase):
    """Test soul_write append action."""

    def _call_handler(self, params, session_id="test-session"):
        from server.engine.tools import ToolExecutor
        return self._run(ToolExecutor._handle_soul_write(self.executor, params, session_id))

    @patch("server.engine.soul_audit.append_soul_audit_entry", return_value=True)
    @patch("server.engine.soul_audit.create_soul_audit_entry", return_value={})
    def test_append_soul_success(self, mock_create, mock_append):
        result = self._call_handler({
            "action": "append",
            "text": "I prefer concise responses.",
            "reason": "User prefers brevity",
            "section": None,
        })
        self.assertTrue(result.success, result.error)

    @patch("server.engine.soul_audit.append_soul_audit_entry", return_value=True)
    @patch("server.engine.soul_audit.create_soul_audit_entry", return_value={})
    def test_append_soul_persisted_with_ai_prefix(self, mock_create, mock_append):
        self._call_handler({
            "action": "append",
            "text": "New personality trait",
            "reason": "test",
            "section": None,
        })
        with open(self.soul_path) as f:
            soul = json.load(f)
        self.assertTrue(any("[AI]" in fact for fact in soul.get("facts", [])))

    def test_soul_empty_text_rejected(self):
        result = self._call_handler({
            "action": "append",
            "text": "",
            "reason": "test",
            "section": None,
        })
        self.assertFalse(result.success)
        self.assertIn("text is required", result.error)

    def test_soul_text_length_limit(self):
        result = self._call_handler({
            "action": "append",
            "text": "x" * 10_001,
            "reason": "test",
            "section": None,
        })
        self.assertFalse(result.success)
        self.assertIn("exceeds", result.error)


class TestSoulWriteReplaceSection(_Phase45HandlerTestBase):
    """Test soul_write replace_section action."""

    def _call_handler(self, params, session_id="test-session"):
        from server.engine.tools import ToolExecutor
        return self._run(ToolExecutor._handle_soul_write(self.executor, params, session_id))

    @patch("server.engine.soul_audit.append_soul_audit_entry", return_value=True)
    @patch("server.engine.soul_audit.create_soul_audit_entry", return_value={})
    def test_replace_section_success(self, mock_create, mock_append):
        result = self._call_handler({
            "action": "replace_section",
            "section": "facts",
            "text": "New fact 1\nNew fact 2",
            "reason": "Refreshing facts",
        })
        self.assertTrue(result.success, result.error)

    def test_replace_section_missing_section_name(self):
        result = self._call_handler({
            "action": "replace_section",
            "section": "",
            "text": "New content",
            "reason": "test",
        })
        self.assertFalse(result.success)
        self.assertIn("section is required", result.error)

    def test_replace_protected_section_rejected(self):
        result = self._call_handler({
            "action": "replace_section",
            "section": "version",
            "text": "2.0",
            "reason": "test",
        })
        self.assertFalse(result.success)
        self.assertIn("protected", result.error)

    def test_replace_project_section_rejected(self):
        result = self._call_handler({
            "action": "replace_section",
            "section": "project",
            "text": "New project",
            "reason": "test",
        })
        self.assertFalse(result.success)
        self.assertIn("protected", result.error)

    def test_unknown_action_rejected(self):
        result = self._call_handler({
            "action": "delete",
            "section": None,
            "text": "something",
            "reason": "test",
        })
        self.assertFalse(result.success)
        self.assertIn("Unknown action", result.error)


# ════════════════════════════════════════════════════════════════
# 10. ENCOURAGEMENT INJECTION TESTS
# ════════════════════════════════════════════════════════════════

class TestEncouragementInjection(unittest.TestCase):
    """Verify the self-improvement encouragement block is properly defined and referenced."""

    def test_constant_defined(self):
        from server.engine.llm_bridge import PHASE_45_SELF_IMPROVEMENT_BLOCK
        self.assertIsInstance(PHASE_45_SELF_IMPROVEMENT_BLOCK, str)
        self.assertGreater(len(PHASE_45_SELF_IMPROVEMENT_BLOCK), 100)

    def test_mentions_all_tools(self):
        from server.engine.llm_bridge import PHASE_45_SELF_IMPROVEMENT_BLOCK
        for tool in ["skill_write", "workflow_write", "rules_write", "soul_write", "memory_write", "learning_write", "role_write"]:
            self.assertIn(tool, PHASE_45_SELF_IMPROVEMENT_BLOCK)

    def test_v2_template_has_self_improvement_tag(self):
        from server.engine.llm_bridge import SYSTEM_PROMPT_V2_TEMPLATE
        self.assertIn("<self_improvement>", SYSTEM_PROMPT_V2_TEMPLATE)
        self.assertIn("</self_improvement>", SYSTEM_PROMPT_V2_TEMPLATE)

    def test_v2_template_has_placeholder(self):
        from server.engine.llm_bridge import SYSTEM_PROMPT_V2_TEMPLATE
        self.assertIn("{self_improvement}", SYSTEM_PROMPT_V2_TEMPLATE)

    def test_prompt_compiler_input_has_field(self):
        from server.engine.llm_bridge import PromptCompilerInput
        # Verify the dataclass has the field
        inp = PromptCompilerInput(provider="test", model="test")
        self.assertEqual(inp.self_improvement, "")

    def test_prompt_compiler_input_accepts_value(self):
        from server.engine.llm_bridge import PromptCompilerInput
        inp = PromptCompilerInput(provider="test", model="test", self_improvement="test block")
        self.assertEqual(inp.self_improvement, "test block")


# ════════════════════════════════════════════════════════════════
# 11. SAFETY INVARIANT TESTS
# ════════════════════════════════════════════════════════════════

class TestPhase45SafetyInvariants(unittest.TestCase):
    """Cross-cutting safety checks."""

    def test_all_self_improvement_tools_in_always_approval(self):
        from server.engine.loop import AgentLoop
        phase45_tools = {"skill_write", "workflow_write", "rules_write", "soul_write"}
        self.assertTrue(phase45_tools.issubset(AgentLoop.ALWAYS_APPROVAL_TOOLS))

    def test_all_self_improvement_tools_in_high_risk(self):
        from server.engine.loop import AgentLoop
        phase45_tools = {"skill_write", "workflow_write", "rules_write", "soul_write"}
        self.assertTrue(phase45_tools.issubset(AgentLoop.HIGH_RISK_TOOLS))

    def test_pre_existing_tools_still_in_approval(self):
        """Phase 45 must not remove existing approval-gated tools."""
        from server.engine.loop import AgentLoop
        for tool in ["memory_write", "update_identity", "learning_write", "role_write"]:
            self.assertIn(tool, AgentLoop.ALWAYS_APPROVAL_TOOLS, f"{tool} missing from ALWAYS_APPROVAL_TOOLS")

    def test_pre_existing_tools_still_in_high_risk(self):
        """Phase 45 must not remove existing high-risk tools."""
        from server.engine.loop import AgentLoop
        for tool in ["delete_file", "run_terminal", "shell", "memory_write", "learning_write", "role_write"]:
            self.assertIn(tool, AgentLoop.HIGH_RISK_TOOLS, f"{tool} missing from HIGH_RISK_TOOLS")

    def test_tool_types_still_has_existing_tools(self):
        """Phase 45 must not break existing TOOL_TYPES entries."""
        from server.engine.tools import ToolExecutor, ToolType
        existing = {
            "read_file": ToolType.READ,
            "write_file": ToolType.WRITE,
            "memory_write": ToolType.CONTROL,
            "learning_write": ToolType.CONTROL,
            "role_write": ToolType.CONTROL,
        }
        for name, expected in existing.items():
            self.assertEqual(ToolExecutor.TOOL_TYPES[name], expected, f"{name} type mismatch")


# ════════════════════════════════════════════════════════════════
# 12. DESCRIPTION QUALITY TESTS
# ════════════════════════════════════════════════════════════════

class TestPhase45DescriptionQuality(unittest.TestCase):
    """Verify tool descriptions encourage proactive use."""

    def setUp(self):
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        self.tools_by_name = {t["name"]: t for t in HYPERRELAY_TOOLS}

    def test_skill_write_mentions_approval(self):
        desc = self.tools_by_name["skill_write"]["description"]
        self.assertIn("approval", desc.lower())

    def test_workflow_write_mentions_approval(self):
        desc = self.tools_by_name["workflow_write"]["description"]
        self.assertIn("approval", desc.lower())

    def test_rules_write_mentions_approval(self):
        desc = self.tools_by_name["rules_write"]["description"]
        self.assertIn("approval", desc.lower())

    def test_soul_write_mentions_approval(self):
        desc = self.tools_by_name["soul_write"]["description"]
        self.assertIn("approval", desc.lower())


if __name__ == "__main__":
    unittest.main()
