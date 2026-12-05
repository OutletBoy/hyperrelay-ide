"""
Feature D: Binary & Environment Detection — Tests

Tests for:
- D-T01: has_binary("python") → True
- D-T02: has_binary("nonexistent_xyz") → False
- D-T03: Cache returns result within TTL
- D-T04: Cache refreshes after TTL
- D-T05: All required bins present → eligible
- D-T06: Missing required bin → ineligible
- D-T07: any_bins with one present → eligible
- D-T08: any_bins with none present → ineligible
- D-T09: Missing env var → ineligible
- D-T10: always: true → eligible regardless
- D-T11: OS mismatch → ineligible
- D-T12: No requirements → always eligible
- D-T13: primaryEnv + configured key → env var injected
- D-T14: inject_skill_env() cleanup restores original env
- D-T15: requires.config with truthy path → eligible
- D-T16: requires.config with falsy path → ineligible + path in missing_config
- D-T17: build_skill_status returns full diagnostic report
- D-T18: Status report includes platform-filtered install options

All tests use mocked binaries — no real binary checks.
"""

import os
import sys
import time
import unittest
from unittest.mock import patch, MagicMock

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.engine.skill_eligibility import (
    has_binary,
    refresh_binary_cache,
    check_eligibility,
    check_config_paths,
    inject_skill_env,
    build_skill_status,
    EligibilityRequirements,
    EligibilityResult,
    InstallOption,
    _reset_binary_cache,
    _get_current_os,
    BINARY_CACHE_TTL_SECONDS,
)


# ════════════════════════════════════════════════════════════════
# D-T01: has_binary("python") → True
# ════════════════════════════════════════════════════════════════

class TestHasBinaryPresent(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    @patch('server.engine.skill_eligibility.shutil.which')
    def test_has_binary_returns_true_when_found(self, mock_which):
        """D-T01: Binary found on PATH → True."""
        mock_which.return_value = "/usr/bin/python"
        self.assertTrue(has_binary("python"))

    @patch('server.engine.skill_eligibility.shutil.which')
    def test_has_binary_never_raises(self, mock_which):
        """has_binary never raises, even on exception."""
        mock_which.side_effect = OSError("Permission denied")
        self.assertFalse(has_binary("broken"))

    def test_has_binary_empty_string(self):
        """Empty string → False without calling which."""
        self.assertFalse(has_binary(""))

    def test_has_binary_none(self):
        """None → False without raising."""
        self.assertFalse(has_binary(None))

    def test_has_binary_whitespace(self):
        """Whitespace-only → False."""
        self.assertFalse(has_binary("   "))


# ════════════════════════════════════════════════════════════════
# D-T02: has_binary("nonexistent_xyz") → False
# ════════════════════════════════════════════════════════════════

class TestHasBinaryMissing(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    @patch('server.engine.skill_eligibility.shutil.which')
    def test_has_binary_returns_false_when_not_found(self, mock_which):
        """D-T02: Binary not on PATH → False."""
        mock_which.return_value = None
        self.assertFalse(has_binary("nonexistent_xyz"))


# ════════════════════════════════════════════════════════════════
# D-T03: Cache returns result within TTL
# ════════════════════════════════════════════════════════════════

class TestBinaryCacheHit(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    @patch('server.engine.skill_eligibility.shutil.which')
    def test_cache_prevents_duplicate_calls(self, mock_which):
        """D-T03: Second call within TTL uses cache, not shutil.which."""
        mock_which.return_value = "/usr/bin/gh"

        result1 = has_binary("gh")
        result2 = has_binary("gh")

        self.assertTrue(result1)
        self.assertTrue(result2)
        self.assertEqual(mock_which.call_count, 1, "shutil.which should only be called once")


# ════════════════════════════════════════════════════════════════
# D-T04: Cache refreshes after TTL
# ════════════════════════════════════════════════════════════════

class TestBinaryCacheExpiry(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    @patch('server.engine.skill_eligibility.shutil.which')
    @patch('server.engine.skill_eligibility.time.monotonic')
    def test_cache_expires_after_ttl(self, mock_time, mock_which):
        """D-T04: Cache expires and re-checks after TTL."""
        mock_which.return_value = "/usr/bin/gh"

        # First call at time 0
        mock_time.return_value = 0.0
        has_binary("gh")

        # Second call at time 30 (within TTL) — should use cache
        mock_time.return_value = 30.0
        has_binary("gh")
        self.assertEqual(mock_which.call_count, 1)

        # Third call at time 61 (past TTL) — should re-check
        mock_time.return_value = 61.0
        has_binary("gh")
        self.assertEqual(mock_which.call_count, 2)

    @patch('server.engine.skill_eligibility.shutil.which')
    def test_refresh_clears_specific_binary(self, mock_which):
        """refresh_binary_cache(name) clears just that entry."""
        mock_which.return_value = "/usr/bin/gh"

        has_binary("gh")
        self.assertEqual(mock_which.call_count, 1)

        refresh_binary_cache("gh")
        has_binary("gh")
        self.assertEqual(mock_which.call_count, 2)

    @patch('server.engine.skill_eligibility.shutil.which')
    def test_refresh_clears_all(self, mock_which):
        """refresh_binary_cache(None) clears entire cache."""
        mock_which.return_value = "/usr/bin/test"

        has_binary("a")
        has_binary("b")
        self.assertEqual(mock_which.call_count, 2)

        refresh_binary_cache()
        has_binary("a")
        has_binary("b")
        self.assertEqual(mock_which.call_count, 4)


# ════════════════════════════════════════════════════════════════
# D-T05: All required bins present → eligible
# ════════════════════════════════════════════════════════════════

class TestAllBinsPresent(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    @patch('server.engine.skill_eligibility.has_binary')
    def test_all_bins_present_eligible(self, mock_has):
        """D-T05: All required binaries present → eligible."""
        mock_has.return_value = True
        reqs = EligibilityRequirements(bins=["gh", "git"])
        result = check_eligibility(reqs)
        self.assertTrue(result.eligible)
        self.assertEqual(result.missing_bins, [])


# ════════════════════════════════════════════════════════════════
# D-T06: Missing required bin → ineligible
# ════════════════════════════════════════════════════════════════

class TestMissingBin(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    @patch('server.engine.skill_eligibility.has_binary')
    def test_missing_bin_ineligible(self, mock_has):
        """D-T06: Missing required binary → ineligible with reason."""
        mock_has.side_effect = lambda name: name != "gh"
        reqs = EligibilityRequirements(bins=["git", "gh"])
        result = check_eligibility(reqs)
        self.assertFalse(result.eligible)
        self.assertIn("gh", result.missing_bins)
        self.assertNotIn("git", result.missing_bins)
        self.assertIn("gh", result.reason)


# ════════════════════════════════════════════════════════════════
# D-T07: any_bins with one present → eligible
# ════════════════════════════════════════════════════════════════

class TestAnyBinsOnePresent(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    @patch('server.engine.skill_eligibility.has_binary')
    def test_any_bins_one_present(self, mock_has):
        """D-T07: At least one of any_bins present → eligible."""
        mock_has.side_effect = lambda name: name == "pip"
        reqs = EligibilityRequirements(any_bins=["pip", "pip3", "uv"])
        result = check_eligibility(reqs)
        self.assertTrue(result.eligible)
        self.assertEqual(result.missing_bins, [])


# ════════════════════════════════════════════════════════════════
# D-T08: any_bins with none present → ineligible
# ════════════════════════════════════════════════════════════════

class TestAnyBinsNonePresent(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    @patch('server.engine.skill_eligibility.has_binary')
    def test_any_bins_none_present(self, mock_has):
        """D-T08: None of any_bins present → ineligible."""
        mock_has.return_value = False
        reqs = EligibilityRequirements(any_bins=["pip", "pip3", "uv"])
        result = check_eligibility(reqs)
        self.assertFalse(result.eligible)
        self.assertEqual(len(result.missing_bins), 3)


# ════════════════════════════════════════════════════════════════
# D-T09: Missing env var → ineligible
# ════════════════════════════════════════════════════════════════

class TestMissingEnv(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    def test_missing_env_ineligible(self):
        """D-T09: Missing required env var → ineligible."""
        # Ensure the env var doesn't exist
        env_name = "_TEST_FEATURE_D_MISSING_VAR_XYZ"
        os.environ.pop(env_name, None)

        reqs = EligibilityRequirements(env=[env_name])
        result = check_eligibility(reqs)
        self.assertFalse(result.eligible)
        self.assertIn(env_name, result.missing_env)

    def test_present_env_eligible(self):
        """Present env var → eligible."""
        env_name = "_TEST_FEATURE_D_PRESENT_VAR"
        os.environ[env_name] = "test_value"
        try:
            reqs = EligibilityRequirements(env=[env_name])
            result = check_eligibility(reqs)
            self.assertTrue(result.eligible)
            self.assertEqual(result.missing_env, [])
        finally:
            os.environ.pop(env_name, None)


# ════════════════════════════════════════════════════════════════
# D-T10: always: true → eligible regardless
# ════════════════════════════════════════════════════════════════

class TestAlwaysActive(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    @patch('server.engine.skill_eligibility.has_binary')
    def test_always_active_ignores_bins(self, mock_has):
        """D-T10: always_active=True → eligible even with missing bins."""
        mock_has.return_value = False
        reqs = EligibilityRequirements(bins=["nonexistent_xyz"])
        result = check_eligibility(reqs, always_active=True)
        self.assertTrue(result.eligible)
        self.assertIn("Always-active", result.reason)

    def test_always_active_respects_user_disable(self):
        """always_active still blocked if user_disabled=True."""
        reqs = EligibilityRequirements()
        result = check_eligibility(reqs, always_active=True, user_disabled=True)
        self.assertFalse(result.eligible)
        self.assertTrue(result.disabled_by_user)

    def test_always_active_respects_scan_block(self):
        """always_active still blocked if scan_verdict='blocked'."""
        reqs = EligibilityRequirements()
        result = check_eligibility(reqs, always_active=True, scan_verdict="blocked")
        self.assertFalse(result.eligible)
        self.assertTrue(result.blocked_by_scan)


# ════════════════════════════════════════════════════════════════
# D-T11: OS mismatch → ineligible
# ════════════════════════════════════════════════════════════════

class TestOsMismatch(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    @patch('server.engine.skill_eligibility._get_current_os')
    def test_os_mismatch_ineligible(self, mock_os):
        """D-T11: Skill requires darwin but running on win32 → ineligible."""
        mock_os.return_value = "win32"
        reqs = EligibilityRequirements(os=["darwin"])
        result = check_eligibility(reqs)
        self.assertFalse(result.eligible)
        self.assertTrue(result.os_mismatch)
        self.assertIn("OS mismatch", result.reason)

    @patch('server.engine.skill_eligibility._get_current_os')
    def test_os_match_eligible(self, mock_os):
        """OS in requirements list → eligible."""
        mock_os.return_value = "darwin"
        reqs = EligibilityRequirements(os=["darwin", "linux"])
        result = check_eligibility(reqs)
        self.assertTrue(result.eligible)
        self.assertFalse(result.os_mismatch)


# ════════════════════════════════════════════════════════════════
# D-T12: No requirements → always eligible
# ════════════════════════════════════════════════════════════════

class TestNoRequirements(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    def test_no_requirements_eligible(self):
        """D-T12: Empty requirements → always eligible."""
        reqs = EligibilityRequirements()
        result = check_eligibility(reqs)
        self.assertTrue(result.eligible)
        self.assertIn("No requirements", result.reason)


# ════════════════════════════════════════════════════════════════
# D-T13: primaryEnv + configured key → env var injected
# ════════════════════════════════════════════════════════════════

class TestEnvInjection(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    def test_env_override_injection(self):
        """D-T13: env_overrides injects config values into os.environ."""
        env_name = "_TEST_FEATURE_D_INJECT"
        os.environ.pop(env_name, None)

        config = {"providers": {"github": {"token": "ghp_test123"}}}
        overrides = {env_name: "providers.github.token"}

        with inject_skill_env(overrides, config) as injected:
            self.assertIn(env_name, injected)
            self.assertEqual(os.environ.get(env_name), "ghp_test123")

        # Verify cleanup
        self.assertIsNone(os.environ.get(env_name))

    def test_primary_env_convention(self):
        """primaryEnv resolves via convention: providers.<name>.api_key."""
        env_name = "GITHUB_TOKEN"
        original = os.environ.get(env_name)
        os.environ.pop(env_name, None)

        config = {"providers": {"github": {"api_key": "ghp_conv123"}}}

        try:
            with inject_skill_env({}, config, primary_env=env_name) as injected:
                self.assertIn(env_name, injected)
                self.assertEqual(os.environ.get(env_name), "ghp_conv123")
        finally:
            # Restore original if it existed
            if original is not None:
                os.environ[env_name] = original
            else:
                os.environ.pop(env_name, None)


# ════════════════════════════════════════════════════════════════
# D-T14: inject_skill_env() cleanup restores original env
# ════════════════════════════════════════════════════════════════

class TestEnvCleanup(unittest.TestCase):

    def test_cleanup_restores_existing_value(self):
        """D-T14: If env var existed before injection, it's restored after."""
        env_name = "_TEST_FEATURE_D_RESTORE"
        os.environ[env_name] = "original_value"

        config = {"key": "injected_value"}
        overrides = {env_name: "key"}

        try:
            with inject_skill_env(overrides, config) as injected:
                self.assertEqual(os.environ[env_name], "injected_value")

            self.assertEqual(os.environ[env_name], "original_value")
        finally:
            os.environ.pop(env_name, None)

    def test_cleanup_removes_new_var(self):
        """If env var didn't exist before, it's removed after."""
        env_name = "_TEST_FEATURE_D_NEW_VAR"
        os.environ.pop(env_name, None)

        config = {"key": "new_value"}
        overrides = {env_name: "key"}

        with inject_skill_env(overrides, config) as injected:
            self.assertEqual(os.environ.get(env_name), "new_value")

        self.assertIsNone(os.environ.get(env_name))

    def test_cleanup_on_exception(self):
        """Env is restored even if an exception occurs inside the context."""
        env_name = "_TEST_FEATURE_D_EXCEPTION"
        os.environ.pop(env_name, None)

        config = {"key": "temp_value"}
        overrides = {env_name: "key"}

        try:
            with inject_skill_env(overrides, config) as injected:
                self.assertEqual(os.environ.get(env_name), "temp_value")
                raise ValueError("Simulated error")
        except ValueError:
            pass

        self.assertIsNone(os.environ.get(env_name))


# ════════════════════════════════════════════════════════════════
# D-T15: requires.config with truthy path → eligible
# ════════════════════════════════════════════════════════════════

class TestConfigPathTruthy(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    def test_truthy_config_path_eligible(self):
        """D-T15: Config path resolves to truthy value → eligible."""
        config = {"providers": {"openai": {"api_key": "sk-test"}}}
        reqs = EligibilityRequirements(config=["providers.openai.api_key"])
        result = check_eligibility(reqs, config=config)
        self.assertTrue(result.eligible)
        self.assertEqual(result.missing_config, [])


# ════════════════════════════════════════════════════════════════
# D-T16: requires.config with falsy path → ineligible
# ════════════════════════════════════════════════════════════════

class TestConfigPathFalsy(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    def test_falsy_config_path_ineligible(self):
        """D-T16: Config path resolves to falsy value → ineligible."""
        config = {"providers": {"openai": {"api_key": ""}}}
        reqs = EligibilityRequirements(config=["providers.openai.api_key"])
        result = check_eligibility(reqs, config=config)
        self.assertFalse(result.eligible)
        self.assertIn("providers.openai.api_key", result.missing_config)

    def test_missing_config_path_ineligible(self):
        """Missing config path → ineligible."""
        config = {"providers": {}}
        reqs = EligibilityRequirements(config=["providers.openai.api_key"])
        result = check_eligibility(reqs, config=config)
        self.assertFalse(result.eligible)
        self.assertIn("providers.openai.api_key", result.missing_config)

    def test_check_config_paths_mixed(self):
        """check_config_paths returns both present and missing."""
        config = {"a": {"b": "value"}, "c": {"d": ""}}
        present, missing = check_config_paths(["a.b", "c.d", "x.y"], config)
        self.assertEqual(present, ["a.b"])
        self.assertIn("c.d", missing)
        self.assertIn("x.y", missing)


# ════════════════════════════════════════════════════════════════
# D-T17: build_skill_status returns full diagnostic report
# ════════════════════════════════════════════════════════════════

class TestBuildSkillStatus(unittest.TestCase):

    def test_status_report_structure(self):
        """D-T17: Status report has all required fields."""
        reqs = EligibilityRequirements()
        result = EligibilityResult(
            eligible=True,
            reason="All requirements met",
            diagnostic_summary="OK",
        )
        status = build_skill_status("github", "GitHub", reqs, result)

        # Verify all required fields
        required_fields = [
            "skill_id", "name", "eligible", "reason",
            "missing_bins", "missing_env", "missing_config",
            "os_mismatch", "install_options", "disabled_by_user",
            "blocked_by_scan", "scan_verdict", "env_injected",
            "diagnostic_summary",
        ]
        for field_name in required_fields:
            self.assertIn(field_name, status, f"Missing field: {field_name}")

        self.assertEqual(status["skill_id"], "github")
        self.assertEqual(status["name"], "GitHub")
        self.assertTrue(status["eligible"])

    def test_status_report_ineligible(self):
        """Status report for ineligible skill has correct reason."""
        reqs = EligibilityRequirements()
        result = EligibilityResult(
            eligible=False,
            reason="Missing binary: gh",
            missing_bins=["gh"],
            diagnostic_summary="Ineligible: Missing binary: gh",
        )
        status = build_skill_status("github", "GitHub", reqs, result)
        self.assertFalse(status["eligible"])
        self.assertIn("gh", status["missing_bins"])
        self.assertIn("gh", status["reason"])


# ════════════════════════════════════════════════════════════════
# D-T18: Status report includes platform-filtered install options
# ════════════════════════════════════════════════════════════════

class TestInstallOptionsFiltering(unittest.TestCase):

    def setUp(self):
        _reset_binary_cache()

    def tearDown(self):
        _reset_binary_cache()

    @patch('server.engine.skill_eligibility.has_binary')
    @patch('server.engine.skill_eligibility._get_current_os')
    def test_platform_filtered_install_options(self, mock_os, mock_has):
        """D-T18: Install options filtered to current platform."""
        mock_os.return_value = "darwin"
        mock_has.return_value = False

        reqs = EligibilityRequirements(
            bins=["gh"],
            install_specs=[
                InstallOption(kind="brew", package="gh", platforms=["darwin", "linux"]),
                InstallOption(kind="winget", package="gh", platforms=["win32"]),
                InstallOption(kind="download", package="https://gh.io", platforms=[]),
            ],
        )
        result = check_eligibility(reqs)
        self.assertFalse(result.eligible)

        # Should include brew and download (darwin or empty platforms), not winget
        kinds = [o.kind for o in result.install_options]
        self.assertIn("brew", kinds)
        self.assertIn("download", kinds)
        self.assertNotIn("winget", kinds)


# ════════════════════════════════════════════════════════════════
# ADDITIONAL: EligibilityRequirements.from_metadata parsing
# ════════════════════════════════════════════════════════════════

class TestFromMetadata(unittest.TestCase):

    def test_flat_format_parsing(self):
        """from_metadata parses flat metadata correctly."""
        meta = {
            "requires": {
                "bins": ["gh", "git"],
                "env": ["GITHUB_TOKEN"],
                "os": ["darwin", "linux"],
            },
            "install": [
                {"kind": "brew", "package": "gh"},
            ],
        }
        reqs = EligibilityRequirements.from_metadata(meta)
        self.assertEqual(reqs.bins, ["gh", "git"])
        self.assertEqual(reqs.env, ["GITHUB_TOKEN"])
        self.assertEqual(reqs.os, ["darwin", "linux"])
        self.assertEqual(len(reqs.install_specs), 1)
        self.assertEqual(reqs.install_specs[0].kind, "brew")

    def test_nested_format_parsing(self):
        """from_metadata parses nested metadata.pinpals format."""
        meta = {
            "metadata": {
                "pinpals": {
                    "requires": {
                        "bins": ["docker"],
                        "anyBins": ["docker-compose", "docker"],
                    },
                    "install": [
                        {"kind": "brew", "package": "docker"},
                    ],
                }
            }
        }
        reqs = EligibilityRequirements.from_metadata(meta)
        self.assertEqual(reqs.bins, ["docker"])
        self.assertEqual(reqs.any_bins, ["docker-compose", "docker"])
        self.assertEqual(len(reqs.install_specs), 1)

    def test_empty_metadata(self):
        """Empty metadata → empty requirements."""
        reqs = EligibilityRequirements.from_metadata({})
        self.assertEqual(reqs.bins, [])
        self.assertEqual(reqs.env, [])
        self.assertEqual(reqs.os, [])

    def test_primary_env_parsing(self):
        """primaryEnv parsed from metadata."""
        meta = {"requires": {"primaryEnv": "GITHUB_TOKEN"}}
        reqs = EligibilityRequirements.from_metadata(meta)
        self.assertEqual(reqs.primary_env, "GITHUB_TOKEN")


if __name__ == '__main__':
    unittest.main()
