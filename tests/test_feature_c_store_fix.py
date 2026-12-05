"""
Feature C: Skill Store Fix — Tests

Tests for:
- C1: Git Trees API directory listing (replaces Contents API)
- C2: search_registry() empty-query fallback to browse
- C3: Pagination logic
- C4: Cache behavior
- C5: Error handling

All tests use mocked GitHub API responses — no network calls.
"""

import json
import os
import sys
import time
import unittest
from unittest.mock import patch, MagicMock

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


# ════════════════════════════════════════════════════════════════
# FIXTURES
# ════════════════════════════════════════════════════════════════

def _make_tree_response(skill_slugs, extra_entries=None):
    """
    Build a mock GitHub Git Trees API response.

    skill_slugs: list of "username/skill-name" strings.
    If a slug has no '/', it is auto-prefixed with 'testuser/' for convenience.
    """
    tree = []
    for raw_slug in skill_slugs:
        slug = raw_slug if "/" in raw_slug else f"testuser/{raw_slug}"
        username = slug.split("/", 1)[0]
        skill_name = slug.split("/", 1)[1]
        # Username directory (depth 1 — should be skipped by listing)
        tree.append({"path": f"skills/{username}", "type": "tree", "sha": "u1"})
        # Skill directory (depth 2 — THIS is what the listing should return)
        tree.append({"path": f"skills/{username}/{skill_name}", "type": "tree", "sha": "abc123"})
        # Nested file entry (should be filtered out — depth 3 blob)
        tree.append({"path": f"skills/{username}/{skill_name}/SKILL.md", "type": "blob", "sha": "def456"})
        # Nested subdir (should be filtered out — depth 3 tree)
        tree.append({"path": f"skills/{username}/{skill_name}/scripts", "type": "tree", "sha": "ghi789"})

    if extra_entries:
        tree.extend(extra_entries)

    return {"sha": "main_sha", "tree": tree, "truncated": False}


def _reset_cache():
    """Reset the module-level directory and metadata caches."""
    import server.engine.skill_registry as sr
    sr._dir_cache = None
    sr._dir_cache_ts = 0.0
    sr._metadata_cache = {}


# The browse/search paths also fetch each skill's SKILL.md from
# raw.githubusercontent.com; with no fake those tests reached the real network
# (stopkill-b's root no-network guard caught it). The fetch fails here, so every
# skill gets its slug-derived defaults, as it would offline.
_raw_patcher = None


def setUpModule():
    global _raw_patcher
    from server.engine.skill_registry import RegistryError
    _raw_patcher = patch('server.engine.skill_registry._github_raw_content',
                         side_effect=RegistryError("no network in tests"))
    _raw_patcher.start()


def tearDownModule():
    _raw_patcher.stop()


# ════════════════════════════════════════════════════════════════
# C1: GIT TREES API DIRECTORY LISTING
# ════════════════════════════════════════════════════════════════

class TestGitTreesDirectoryListing(unittest.TestCase):
    """Test _get_skills_directory_listing() with Git Trees API."""

    def setUp(self):
        _reset_cache()

    def tearDown(self):
        _reset_cache()

    @patch('server.engine.skill_registry._github_api_request')
    def test_extracts_direct_child_directories(self, mock_api):
        """Depth-2 skill directories under skills/{user}/{skill} should be returned."""
        mock_api.return_value = _make_tree_response(["alice/git", "bob/docker", "carol/python"])

        from server.engine.skill_registry import _get_skills_directory_listing
        dirs = _get_skills_directory_listing(force_refresh=True)

        self.assertEqual(len(dirs), 3)
        names = [d["name"] for d in dirs]
        self.assertIn("alice/git", names)
        self.assertIn("bob/docker", names)
        self.assertIn("carol/python", names)
        # Check author and skill_name fields
        by_name = {d["name"]: d for d in dirs}
        self.assertEqual(by_name["alice/git"]["author"], "alice")
        self.assertEqual(by_name["alice/git"]["skill_name"], "git")

    @patch('server.engine.skill_registry._github_api_request')
    def test_filters_out_nested_subdirs(self, mock_api):
        """Depth-3 directories (skills/user/skill/scripts) should NOT appear in results."""
        mock_api.return_value = _make_tree_response(["user1/myskill"])
        from server.engine.skill_registry import _get_skills_directory_listing
        dirs = _get_skills_directory_listing(force_refresh=True)

        # Should have exactly 1 entry: user1/myskill
        self.assertEqual(len(dirs), 1)
        self.assertEqual(dirs[0]["name"], "user1/myskill")

    @patch('server.engine.skill_registry._github_api_request')
    def test_filters_out_blob_entries(self, mock_api):
        """Blob (file) entries should not be returned, only tree (directory) entries."""
        mock_api.return_value = _make_tree_response(["user1/curl-skill"])
        from server.engine.skill_registry import _get_skills_directory_listing
        dirs = _get_skills_directory_listing(force_refresh=True)

        # Only directory entry, not SKILL.md blob
        self.assertEqual(len(dirs), 1)
        self.assertEqual(dirs[0]["name"], "user1/curl-skill")

    @patch('server.engine.skill_registry._github_api_request')
    def test_filters_hidden_directories(self, mock_api):
        """Hidden directories (starting with '.') should be excluded."""
        tree_resp = _make_tree_response(["user1/visible-skill"])
        tree_resp["tree"].append({"path": "skills/.github", "type": "tree", "sha": "x"})
        tree_resp["tree"].append({"path": "skills/user1/.hidden", "type": "tree", "sha": "y"})
        tree_resp["tree"].append({"path": "skills/.secret/hack", "type": "tree", "sha": "z"})
        mock_api.return_value = tree_resp

        from server.engine.skill_registry import _get_skills_directory_listing
        dirs = _get_skills_directory_listing(force_refresh=True)

        names = [d["name"] for d in dirs]
        self.assertEqual(names, ["user1/visible-skill"])

    @patch('server.engine.skill_registry._github_api_request')
    def test_deduplicates_entries(self, mock_api):
        """Duplicate directory entries should be deduplicated."""
        tree_resp = _make_tree_response(["user1/dupe-skill"])
        # Add a duplicate
        tree_resp["tree"].append({"path": "skills/user1/dupe-skill", "type": "tree", "sha": "dup"})
        mock_api.return_value = tree_resp

        from server.engine.skill_registry import _get_skills_directory_listing
        dirs = _get_skills_directory_listing(force_refresh=True)

        names = [d["name"] for d in dirs]
        self.assertEqual(names.count("user1/dupe-skill"), 1)

    @patch('server.engine.skill_registry._github_api_request')
    def test_sorts_alphabetically(self, mock_api):
        """Results should be sorted alphabetically (case-insensitive)."""
        mock_api.return_value = _make_tree_response(["zach/Zsh", "alice/aws", "dan/Docker", "bob/babel"])

        from server.engine.skill_registry import _get_skills_directory_listing
        dirs = _get_skills_directory_listing(force_refresh=True)

        names = [d["name"] for d in dirs]
        self.assertEqual(names, ["alice/aws", "bob/babel", "dan/Docker", "zach/Zsh"])

    @patch('server.engine.skill_registry._github_api_request')
    def test_handles_large_tree(self, mock_api):
        """Should handle repositories with 2000+ skill directories (beyond Contents API limit)."""
        skill_slugs = [f"user-{i:04d}/skill-{i:04d}" for i in range(2000)]
        mock_api.return_value = _make_tree_response(skill_slugs)

        from server.engine.skill_registry import _get_skills_directory_listing
        dirs = _get_skills_directory_listing(force_refresh=True)

        self.assertEqual(len(dirs), 2000)

    @patch('server.engine.skill_registry._github_api_request')
    def test_calls_trees_api_not_contents_api(self, mock_api):
        """Verify the endpoint called is git/trees, NOT contents."""
        mock_api.return_value = _make_tree_response(["test"])

        from server.engine.skill_registry import _get_skills_directory_listing
        _get_skills_directory_listing(force_refresh=True)

        call_args = mock_api.call_args
        endpoint = call_args[0][0]
        self.assertIn("git/trees", endpoint)
        self.assertNotIn("contents", endpoint)
        # Check recursive parameter
        params = call_args[1].get("params") or (call_args[0][1] if len(call_args[0]) > 1 else {})
        self.assertEqual(params.get("recursive"), "1")

    @patch('server.engine.skill_registry._github_api_request')
    def test_raises_on_invalid_response(self, mock_api):
        """Should raise RegistryError if API returns unexpected format."""
        mock_api.return_value = ["unexpected", "list", "format"]

        from server.engine.skill_registry import _get_skills_directory_listing, RegistryError
        with self.assertRaises(RegistryError) as ctx:
            _get_skills_directory_listing(force_refresh=True)
        self.assertIn("tree", str(ctx.exception).lower())

    @patch('server.engine.skill_registry._github_api_request')
    def test_ignores_non_skills_prefix_entries(self, mock_api):
        """Entries outside the skills/ prefix should be ignored."""
        tree_resp = _make_tree_response(["user1/legit-skill"])
        tree_resp["tree"].extend([
            {"path": "docs/README.md", "type": "blob", "sha": "a"},
            {"path": "src/index.ts", "type": "blob", "sha": "b"},
            {"path": "other-dir", "type": "tree", "sha": "c"},
        ])
        mock_api.return_value = tree_resp

        from server.engine.skill_registry import _get_skills_directory_listing
        dirs = _get_skills_directory_listing(force_refresh=True)
        self.assertEqual(len(dirs), 1)
        self.assertEqual(dirs[0]["name"], "user1/legit-skill")


# ════════════════════════════════════════════════════════════════
# C2: SEARCH FALLBACK TO BROWSE ON EMPTY QUERY
# ════════════════════════════════════════════════════════════════

class TestSearchEmptyQueryFallback(unittest.TestCase):
    """Test that search_registry() with empty query falls back to browse."""

    def setUp(self):
        _reset_cache()

    def tearDown(self):
        _reset_cache()

    @patch('server.engine.skill_registry._github_api_request')
    def test_empty_string_returns_browse_results(self, mock_api):
        """Empty query should return browse results, not raise an error."""
        mock_api.return_value = _make_tree_response(["user1/skill-a", "user2/skill-b", "user3/skill-c"])

        from server.engine.skill_registry import search_registry
        skills, total = search_registry(query="", page=1)

        self.assertEqual(total, 3)
        self.assertEqual(len(skills), 3)

    @patch('server.engine.skill_registry._github_api_request')
    def test_whitespace_query_returns_browse_results(self, mock_api):
        """Whitespace-only query should fall back to browse."""
        mock_api.return_value = _make_tree_response(["u/x", "u/y"])

        from server.engine.skill_registry import search_registry
        skills, total = search_registry(query="   ", page=1)

        self.assertEqual(total, 2)

    @patch('server.engine.skill_registry._github_api_request')
    def test_none_query_returns_browse_results(self, mock_api):
        """None query should fall back to browse."""
        mock_api.return_value = _make_tree_response(["u/z"])

        from server.engine.skill_registry import search_registry
        skills, total = search_registry(query=None, page=1)

        self.assertEqual(total, 1)

    @patch('server.engine.skill_registry._github_api_request')
    def test_nonempty_query_filters_results(self, mock_api):
        """Non-empty query should filter by substring match."""
        mock_api.return_value = _make_tree_response(["alice/docker", "alice/docker-compose", "bob/git", "carol/python"])

        from server.engine.skill_registry import search_registry
        skills, total = search_registry(query="docker", page=1)

        self.assertEqual(total, 2)
        ids = [s.id for s in skills]
        self.assertIn("alice/docker", ids)
        self.assertIn("alice/docker-compose", ids)

    @patch('server.engine.skill_registry._github_api_request')
    def test_search_is_case_insensitive(self, mock_api):
        """Search should be case-insensitive."""
        mock_api.return_value = _make_tree_response(["u/Docker", "u/DOCKER-Pro", "u/git"])

        from server.engine.skill_registry import search_registry
        skills, total = search_registry(query="docker", page=1)

        self.assertEqual(total, 2)


# ════════════════════════════════════════════════════════════════
# C3: PAGINATION
# ════════════════════════════════════════════════════════════════

class TestPagination(unittest.TestCase):
    """Test pagination in browse and search."""

    def setUp(self):
        _reset_cache()

    def tearDown(self):
        _reset_cache()

    @patch('server.engine.skill_registry._github_api_request')
    def test_browse_first_page(self, mock_api):
        """First page of 50 skills with page_size=20 should return 20."""
        skill_slugs = [f"user/skill-{i:03d}" for i in range(50)]
        mock_api.return_value = _make_tree_response(skill_slugs)

        from server.engine.skill_registry import browse_registry
        skills, total = browse_registry(page=1, page_size=20)

        self.assertEqual(total, 50)
        self.assertEqual(len(skills), 20)

    @patch('server.engine.skill_registry._github_api_request')
    def test_browse_last_page_partial(self, mock_api):
        """Last page should have remaining items if not evenly divisible."""
        skill_slugs = [f"u/s-{i}" for i in range(25)]
        mock_api.return_value = _make_tree_response(skill_slugs)

        from server.engine.skill_registry import browse_registry
        skills, total = browse_registry(page=2, page_size=20)

        self.assertEqual(total, 25)
        self.assertEqual(len(skills), 5)

    @patch('server.engine.skill_registry._github_api_request')
    def test_browse_beyond_last_page(self, mock_api):
        """Page beyond total should return empty list."""
        skill_slugs = [f"u/s-{i}" for i in range(10)]
        mock_api.return_value = _make_tree_response(skill_slugs)

        from server.engine.skill_registry import browse_registry
        skills, total = browse_registry(page=100, page_size=20)

        self.assertEqual(total, 10)
        self.assertEqual(len(skills), 0)

    @patch('server.engine.skill_registry._github_api_request')
    def test_search_pagination(self, mock_api):
        """Search results should also paginate correctly."""
        skill_slugs = [f"user/docker-{i}" for i in range(30)] + [f"user/git-{i}" for i in range(10)]
        mock_api.return_value = _make_tree_response(skill_slugs)

        from server.engine.skill_registry import search_registry
        skills_p1, total = search_registry(query="docker", page=1, page_size=20)
        skills_p2, total2 = search_registry(query="docker", page=2, page_size=20)

        self.assertEqual(total, 30)
        self.assertEqual(total2, 30)
        self.assertEqual(len(skills_p1), 20)
        self.assertEqual(len(skills_p2), 10)

    @patch('server.engine.skill_registry._github_api_request')
    def test_custom_page_size(self, mock_api):
        """Custom page_size should be respected."""
        skill_slugs = [f"u/s-{i}" for i in range(15)]
        mock_api.return_value = _make_tree_response(skill_slugs)

        from server.engine.skill_registry import browse_registry
        skills, total = browse_registry(page=1, page_size=5)

        self.assertEqual(total, 15)
        self.assertEqual(len(skills), 5)

    @patch('server.engine.skill_registry._github_api_request')
    def test_search_fallback_respects_page_size(self, mock_api):
        """Empty search fallback should respect the page_size parameter."""
        skill_slugs = [f"u/s-{i}" for i in range(50)]
        mock_api.return_value = _make_tree_response(skill_slugs)

        from server.engine.skill_registry import search_registry
        skills, total = search_registry(query="", page=1, page_size=10)

        self.assertEqual(total, 50)
        self.assertEqual(len(skills), 10)


# ════════════════════════════════════════════════════════════════
# C4: CACHE BEHAVIOR
# ════════════════════════════════════════════════════════════════

class TestDirectoryCache(unittest.TestCase):
    """Test the module-level cache for directory listings."""

    def setUp(self):
        _reset_cache()

    def tearDown(self):
        _reset_cache()

    @patch('server.engine.skill_registry._github_api_request')
    def test_cache_prevents_duplicate_api_calls(self, mock_api):
        """Second call within TTL should use cache, not call API again."""
        mock_api.return_value = _make_tree_response(["u/cached-skill"])

        from server.engine.skill_registry import _get_skills_directory_listing
        _get_skills_directory_listing(force_refresh=True)
        _get_skills_directory_listing()  # Should use cache

        self.assertEqual(mock_api.call_count, 1)

    @patch('server.engine.skill_registry._github_api_request')
    def test_force_refresh_bypasses_cache(self, mock_api):
        """force_refresh=True should call API even if cache is valid."""
        mock_api.return_value = _make_tree_response(["u/skill"])

        from server.engine.skill_registry import _get_skills_directory_listing
        _get_skills_directory_listing(force_refresh=True)
        _get_skills_directory_listing(force_refresh=True)

        self.assertEqual(mock_api.call_count, 2)

    @patch('server.engine.skill_registry._github_api_request')
    def test_cache_expires_after_ttl(self, mock_api):
        """Cache should expire after DIR_CACHE_TTL_SECONDS."""
        mock_api.return_value = _make_tree_response(["u/skill"])

        import server.engine.skill_registry as sr
        from server.engine.skill_registry import _get_skills_directory_listing

        _get_skills_directory_listing(force_refresh=True)
        # Simulate cache expiry by backdating timestamp
        sr._dir_cache_ts = time.time() - sr.DIR_CACHE_TTL_SECONDS - 1

        _get_skills_directory_listing()  # Should call API again

        self.assertEqual(mock_api.call_count, 2)


# ════════════════════════════════════════════════════════════════
# C5: REGISTRY SKILL SUMMARY DATA CLASS
# ════════════════════════════════════════════════════════════════

class TestRegistrySkillSummary(unittest.TestCase):
    """Test the RegistrySkillSummary data class serialization."""

    def test_to_dict_roundtrip(self):
        from server.engine.skill_registry import RegistrySkillSummary
        s = RegistrySkillSummary(
            id="test-skill",
            name="Test Skill",
            description="A test",
            author="testauthor",
            version="1.0",
            tags=["test", "example"],
            category="utility",
        )
        d = s.to_dict()
        self.assertEqual(d["id"], "test-skill")
        self.assertEqual(d["name"], "Test Skill")
        self.assertEqual(d["tags"], ["test", "example"])

        # Roundtrip
        s2 = RegistrySkillSummary.from_dict(d)
        self.assertEqual(s2.id, s.id)
        self.assertEqual(s2.name, s.name)
        self.assertEqual(s2.tags, s.tags)

    def test_from_dict_defaults(self):
        from server.engine.skill_registry import RegistrySkillSummary
        s = RegistrySkillSummary.from_dict({})
        self.assertEqual(s.id, "")
        self.assertEqual(s.version, "1.0")
        self.assertEqual(s.stars, 0)
        self.assertEqual(s.tags, [])
        self.assertEqual(s.category, "general")


# ════════════════════════════════════════════════════════════════
# C6: BROWSE REGISTRY RETURNS CORRECT SUMMARIES
# ════════════════════════════════════════════════════════════════

class TestBrowseRegistrySummaries(unittest.TestCase):
    """Test that browse_registry returns properly structured summaries."""

    def setUp(self):
        _reset_cache()

    def tearDown(self):
        _reset_cache()

    @patch('server.engine.skill_registry._github_api_request')
    def test_browse_returns_summaries_with_correct_fields(self, mock_api):
        mock_api.return_value = _make_tree_response(["alice/my-awesome-skill"])

        from server.engine.skill_registry import browse_registry
        skills, total = browse_registry(page=1)

        self.assertEqual(total, 1)
        s = skills[0]
        self.assertEqual(s.id, "alice/my-awesome-skill")
        self.assertEqual(s.name, "my-awesome-skill")  # skill_name part, not full slug
        self.assertEqual(s.author, "alice")  # extracted from slug
        self.assertIn("community", s.tags)
        self.assertEqual(s.version, "latest")

    @patch('server.engine.skill_registry._github_api_request')
    def test_browse_empty_repo(self, mock_api):
        """An empty repo should return empty list and total 0."""
        mock_api.return_value = {"sha": "abc", "tree": [], "truncated": False}

        from server.engine.skill_registry import browse_registry
        skills, total = browse_registry(page=1)

        self.assertEqual(total, 0)
        self.assertEqual(skills, [])


if __name__ == '__main__':
    unittest.main()
