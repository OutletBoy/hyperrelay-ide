"""
SB-3.49 Observability Sweep -- Log-warning contract tests
==========================================================
Pins the observability requirement added across 8 server/engine_rebuild
modules at audit seal 79b1d31.

For each representative site: patch the module's logger, trigger the
exception path, and assert a warning (or debug) was emitted with a
meaningful message fragment.  Recovery behaviour is UNCHANGED -- only
observability is verified here.

Sites covered (6 of 13 changed):
  1. assembler.py -- gather_environment failure -> _log.warning
  2. bash_parser.walker -- _collect_cmd_pairs walk failure -> logger.warning
  3. bash_parser.walker -- has_dangerous_pattern failure -> logger.warning
  4. dynamic_registry -- _build_agent_role failure -> logger.warning
  5. token_counter -- _build_encoder outer failure -> _log.warning
  6. worktree_manager -- merge --abort failure -> _log.debug

Audit seal: 79b1d31
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


# ===========================================================================
# 1. assembler.py -- gather_environment failure
# ===========================================================================

class TestAssemblerGatherEnvironmentObservability:
    """gather_environment failure must produce a _log.warning, not silent skip."""

    def test_warning_emitted_when_gather_environment_raises(self, tmp_path):
        """Patching gather_environment to raise must trigger a warning log."""
        from server.engine_rebuild import assembler

        dummy_config = MagicMock()
        dummy_config.project_root = str(tmp_path)
        dummy_config.model = "claude-3-opus"
        dummy_config.provider = "anthropic"
        dummy_config.session_context = {"is_interactive": True, "has_append_prompt": False}
        dummy_config.bare_mode = False
        dummy_config.language_preference = None
        dummy_config.output_style = None
        dummy_config.role_id = "raw_mode"
        dummy_config.agent_id = ""
        dummy_config.agent_display_name = ""
        dummy_config.enabled_tools = ()
        dummy_config.relay_dir = str(tmp_path)
        dummy_config.mcp_server_names = None
        dummy_config.mcp_tool_names = None

        with patch.object(assembler, "_log") as mock_log, \
             patch("server.engine_rebuild.assembler.gather_environment",
                   side_effect=RuntimeError("disk unavailable")), \
             patch("server.engine_rebuild.assembler.evaluate_registry",
                   return_value=[]), \
             patch("server.engine_rebuild.assembler.build_context_from_config",
                   return_value=MagicMock()), \
             patch("server.engine_rebuild.assembler.detect_session_kind",
                   return_value="standard"), \
             patch("server.engine_rebuild.assembler.get_identity_prefix",
                   return_value=""), \
             patch("server.engine_rebuild.assembler._STATIC_PRODUCERS", []):
            try:
                assembler.assemble(dummy_config)
            except Exception:
                pass  # assemble may still fail for unrelated reasons

        mock_log.warning.assert_called_once()
        call_args = mock_log.warning.call_args
        # The message should mention gather_environment or environment facts
        msg_fragment = call_args[0][0].lower()
        assert "gather_environment" in msg_fragment or "environment" in msg_fragment


# ===========================================================================
# 2 & 3. bash_parser.walker -- _collect_cmd_pairs and has_dangerous_pattern
# ===========================================================================

class TestWalkerCollectCmdPairsObservability:
    """_collect_cmd_pairs walk failure must emit a logger.warning and RAISE.

    Changed by permsafe-A addendum 3 (C10): the walk used to log and return
    the pairs found so far, so a command after the failure point was dropped
    from the danger check. It now logs and re-raises; ``parse_bash_command``
    turns the error into ``parse_failed`` (the never_auto card)."""

    def test_warning_emitted_on_walk_error(self):
        """When the inner _walk generator raises, a warning is logged and the
        error propagates -- never a partial list."""
        import pytest
        import server.engine_rebuild.bash_parser.walker as walker_mod
        from server.engine_rebuild.bash_parser.nodes import EmptyNode

        boom_node = EmptyNode()

        with patch.object(walker_mod, "_walk", side_effect=AttributeError("broken node")), \
             patch.object(walker_mod, "logger") as mock_logger:
            with pytest.raises(AttributeError):
                walker_mod._collect_cmd_pairs(boom_node)

        mock_logger.warning.assert_called_once()
        msg = mock_logger.warning.call_args[0][0]
        assert "_collect_cmd_pairs" in msg or "AST" in msg


class TestWalkerHasDangerousPatternObservability:
    """has_dangerous_pattern failure must emit a log and fail CLOSED (True).

    Story (stale-test fix, 2026-09-23): the SB-3.49 sweep (db764150,
    2026-04-26) originally put the try/except + logger.warning INLINE in
    has_dangerous_pattern, returning False (safe) on an unexpected error.
    Two later commits moved this piece by piece:
      - fed475b6 (A0a, 2026-06-07) extracted the match loop into
        shell_danger.matches_danger; has_dangerous_pattern became a thin
        `return matches_danger(collect_cmd_pairs(ast.root), patterns,
        bash_flag_matcher)` with NO try/except of its own -- the original
        patch target `walker_mod._collect_cmd_pairs` stopped being what the
        call site calls (it calls the public `collect_cmd_pairs`; the
        underscore name survives only as a back-compat alias variable that
        this call site no longer reads).
      - 01d44d7d (G-R1 floor-hardening, 2026-07-16, same day as f26c1c9b)
        deliberately flipped matches_danger's own except-block from
        fail-open (False, logger.warning, on shell_danger's own logger) to
        fail-CLOSED (True, logger.error): "an unexpected matcher error now
        returns DANGEROUS(True) not silent-allow" -- a fail-open floor was
        judged worse than an over-block. See also
        tests/sprint_c2/test_nested_interpreter_floor.py::
        test_matches_danger_fails_closed_on_matcher_exception, which pins
        the result-value half of this contract directly on matches_danger;
        this test pins the log-observability half through the public
        walker.has_dangerous_pattern entry point (the site SB-3.49 named)."""

    def test_scan_error_fails_closed_and_logs(self):
        """When the danger-matching engine raises mid-scan, has_dangerous_pattern
        must return True (DANGEROUS, fail-closed) and shell_danger must log
        the error -- not a silent False."""
        import server.engine_rebuild.bash_parser.walker as walker_mod
        from server.engine_rebuild.bash_parser.nodes import BashAST, EmptyNode

        ast_obj = BashAST(root=EmptyNode())

        def _boom_pairs(root):
            def _gen():
                raise TypeError("unexpected type")
                yield  # pragma: no cover -- unreachable; makes this a generator
            return _gen()

        with patch.object(walker_mod, "collect_cmd_pairs", side_effect=_boom_pairs), \
             patch("server.engine_rebuild.shell_danger.logger") as mock_logger:
            result = walker_mod.has_dangerous_pattern(ast_obj, [])

        assert result is True, (
            "an unexpected scan error must fail CLOSED (dangerous), not silent-allow"
        )
        mock_logger.error.assert_called_once()
        msg = mock_logger.error.call_args[0][0]
        assert "matches_danger" in msg or "fail-closed" in msg.lower()


# ===========================================================================
# 4. dynamic_registry -- _build_agent_role failure
# ===========================================================================

class TestDynamicRegistryBuildAgentRoleObservability:
    """_build_agent_role failure must emit a logger.warning and return None."""

    def _make_ctx(self, relay_dir: str):
        from server.engine_rebuild.dynamic_registry import SectionBuildContext
        return SectionBuildContext(
            agent_name="TestAgent",
            provider="anthropic",
            model="claude-3-opus",
            project_root=relay_dir,
            relay_dir=relay_dir,
            enabled_tools=(),
            language_preference=None,
            output_style=None,
            is_fast_mode=False,
            environment_facts=None,
            scratchpad_dir=None,
            mcp_server_names=None,
            mcp_tool_names=None,
            memory_content=None,
            session_context={},
            role_id="my_role",
            agent_display_name="TestAgent",
            agent_id="agent_1",
        )

    def test_warning_emitted_when_roles_json_missing(self, tmp_path):
        """A missing roles.json raises FileNotFoundError; logger.warning must fire."""
        import server.engine_rebuild.dynamic_registry as dr_mod

        ctx = self._make_ctx(str(tmp_path))  # no roles.json created

        with patch.object(dr_mod, "logger") as mock_logger:
            result = dr_mod._build_agent_role(ctx)

        assert result is None
        mock_logger.warning.assert_called_once()
        msg_args = mock_logger.warning.call_args[0]
        # First arg is the format string; should contain 'role' context
        assert "role" in msg_args[0].lower() or "agent_role" in msg_args[0].lower()


# ===========================================================================
# 5. token_counter -- _build_encoder outer failure
# ===========================================================================

class TestTokenCounterBuildEncoderObservability:
    """The tiktoken-load except must emit a warning log and return None.

    Story (stale-test fix, 2026-09-23): Sprint 1M F3 (29e8d6f9, 2026-04-29)
    migrated the per-provider encoder-building logic (formerly
    token_counter._build_encoder) into server/engine_rebuild/tokenizers/.
    token_counter.py no longer has a _build_encoder function, and no longer
    holds a persistent `tiktoken` module attribute (only a probe-then-`del`
    used to compute the back-compat _TIKTOKEN_AVAILABLE flag) -- so patching
    tc_mod.tiktoken raised AttributeError before the test body even ran.
    The equivalent site today is CL100kEncoder._ensure_encoder in
    tokenizers/_base.py, which holds its own module-level `_tiktoken` /
    `_TIKTOKEN_AVAILABLE` pair and its own `_log.warning` on load failure."""

    def test_warning_on_unexpected_tiktoken_error(self):
        """An unexpected error from tiktoken must trigger _log.warning."""
        import server.engine_rebuild.tokenizers._base as base_mod

        # Simulate tiktoken present but raising something unexpected
        fake_tiktoken = MagicMock()
        fake_tiktoken.get_encoding.side_effect = OSError("tiktoken broken")

        encoder = base_mod.CL100kEncoder()
        with patch.object(base_mod, "_tiktoken", fake_tiktoken), \
             patch.object(base_mod, "_TIKTOKEN_AVAILABLE", True), \
             patch.object(base_mod, "_log") as mock_log:
            result = encoder._ensure_encoder()

        assert result is None
        mock_log.warning.assert_called_once()
        msg = mock_log.warning.call_args[0][0]
        assert "encoder" in msg.lower() or "cl100k" in msg.lower()


# ===========================================================================
# 6. worktree_manager -- merge --abort failure
# ===========================================================================

class TestWorktreeManagerMergeAbortObservability:
    """Best-effort merge --abort failure must emit _log.debug and not re-raise."""

    def test_debug_emitted_when_merge_abort_raises(self, tmp_path):
        """When subprocess.run on merge --abort raises, _log.debug must fire."""
        import server.engine_rebuild.worktree_manager as wm_mod
        from server.engine_rebuild.worktree_manager import WorktreeHandle, WorktreeError
        from datetime import datetime, timezone

        session_id = "sess-obs-test"
        handle = WorktreeHandle(
            session_id=session_id,
            branch="feature-x",
            path=str(tmp_path / "wt"),
            repo_root=str(tmp_path),
            created_at=datetime.now(timezone.utc),
        )

        # Register the handle so merge_worktree can look it up.
        with wm_mod._lock:
            wm_mod._registry[session_id] = handle

        try:
            # _run_git is called multiple times inside merge_worktree:
            # 1. symbolic-ref (via subprocess.run directly) -> returns non-zero
            # 2. rev-parse HEAD -> returns sha
            # 3. checkout target_branch -> ok
            # 4. merge --no-ff -> raises WorktreeError (triggers cleanup)
            # 5. subprocess.run for merge --abort -> raises PermissionError
            # 6. checkout pre_merge_ref -> ok (best-effort restore)
            def _selective_run_git(args, cwd=None):  # noqa: ARG001
                """Raise WorktreeError on the merge step; succeed otherwise."""
                if args and args[0] == "merge" and "--no-ff" in args:
                    raise WorktreeError("merge conflict")
                proc = MagicMock()
                proc.returncode = 0
                proc.stdout = "abc1234\n"
                proc.stderr = ""
                return proc

            def _selective_subprocess_run(cmd, **kwargs):
                """For symbolic-ref: return non-zero. For merge --abort: raise."""
                if "--abort" in cmd:
                    raise PermissionError("cannot abort")
                proc = MagicMock()
                proc.returncode = 1  # symbolic-ref fails -> triggers rev-parse fallback
                proc.stdout = ""
                proc.stderr = ""
                return proc

            with patch.object(wm_mod, "_run_git", side_effect=_selective_run_git), \
                 patch("subprocess.run", side_effect=_selective_subprocess_run), \
                 patch.object(wm_mod, "_log") as mock_log:
                with pytest.raises(WorktreeError):
                    wm_mod.merge_worktree(session_id)

            mock_log.debug.assert_called()
            msg = mock_log.debug.call_args[0][0]
            assert "merge" in msg.lower() or "abort" in msg.lower()
        finally:
            with wm_mod._lock:
                wm_mod._registry.pop(session_id, None)
