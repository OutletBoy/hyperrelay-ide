from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from server.engine.identity import (
    IdentityCompilationCache,
    build_identity_file_refs,
    compile_identity_payload,
    load_profile_registry,
    read_identity_documents,
)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _seed_identity_tree(home_root: Path, project_root: Path) -> None:
    shared_dir = home_root / ".pinpals" / "identity" / "shared"
    profile_dir = home_root / ".pinpals" / "identity" / "profiles" / "shared-default"
    project_identity_dir = project_root / ".pinpals" / "identity"

    _write(
        shared_dir / "RULES.md",
        "---\nversion: 2\nlast_updated: 2026-03-09T00:00:00Z\nschema: identity-doc@1\ncontributors:\n  - tests\n---\nAlways be precise and explicit.\n",
    )
    _write(
        shared_dir / "USER.md",
        "---\nversion: 1\nlast_updated: 2026-03-09T00:01:00Z\nschema: identity-doc@1\n---\nThe user prefers phase-by-phase explanations.\n",
    )
    _write(
        shared_dir / "DREAMS.md",
        "---\nversion: 1\nlast_updated: 2026-03-09T00:02:00Z\nschema: identity-doc@1\n---\nBuild a world-class IDE with disciplined rollout gates.\n",
    )
    _write(
        profile_dir / "SOUL.md",
        "---\nversion: 1\nlast_updated: 2026-03-09T00:03:00Z\nschema: identity-doc@1\nprofile_id: shared-default\n---\nStay surgical and production-minded.\n",
    )
    _write(
        profile_dir / "IDENTITY.md",
        "---\nversion: 1\nlast_updated: 2026-03-09T00:04:00Z\nschema: identity-doc@1\nprofile_id: shared-default\n---\nYou are the Lead Systems Architect & Co-Engineer.\n",
    )
    _write(
        profile_dir / "MEMORY.md",
        "---\nversion: 1\nlast_updated: 2026-03-09T00:05:00Z\nschema: identity-doc@1\nprofile_id: shared-default\n---\nRemember to preserve existing behavior.\n",
    )
    _write(
        project_identity_dir / "PROJECT.md",
        "---\nversion: 1\nlast_updated: 2026-03-09T00:06:00Z\nschema: identity-doc@1\n---\nThis workspace is HyperRelay.\n",
    )

    registry_path = home_root / ".pinpals" / "identity" / "profile_registry.json"
    registry_payload = {
        "version": 1,
        "profiles": [
            {
                "id": "shared-default",
                "name": "Shared Default",
                "description": "Baseline shared identity profile.",
                "scope": "global",
                "source": "native",
                "paths": {
                    "soul": str(profile_dir / "SOUL.md"),
                    "identity": str(profile_dir / "IDENTITY.md"),
                    "memory": str(profile_dir / "MEMORY.md"),
                },
            }
        ],
    }
    _write(registry_path, json.dumps(registry_payload, indent=2))


class TestT3Phase1IdentitySubstrate(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.temp_root = Path(self._tmp.name)
        self.home_root = self.temp_root / "home"
        self.project_root = self.temp_root / "project"
        self.home_root.mkdir(parents=True, exist_ok=True)
        self.project_root.mkdir(parents=True, exist_ok=True)
        _seed_identity_tree(self.home_root, self.project_root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_build_identity_file_refs_uses_canonical_order(self) -> None:
        refs = build_identity_file_refs(
            project_root=str(self.project_root),
            profile_id="shared-default",
            user_home=str(self.home_root),
        )
        self.assertEqual(
            [ref.category for ref in refs],
            ["rules", "user", "project", "soul", "identity", "memory", "dreams"],
        )

    def test_read_identity_documents_strips_frontmatter_from_body(self) -> None:
        refs = build_identity_file_refs(
            project_root=str(self.project_root),
            profile_id="shared-default",
            user_home=str(self.home_root),
        )
        documents = read_identity_documents(refs)
        rules_document = next(document for document in documents if document.ref.category == "rules")
        self.assertEqual(rules_document.header.version, 2)
        self.assertEqual(rules_document.header.contributors, ("tests",))
        self.assertIn("Always be precise and explicit.", rules_document.body_text)
        self.assertNotIn("contributors:", rules_document.body_text)

    def test_registry_load_and_cache_invalidation_follow_source_hashes(self) -> None:
        registry = load_profile_registry(user_home=str(self.home_root))
        self.assertEqual(registry.version, 1)
        self.assertEqual(registry.profiles[0].id, "shared-default")

        cache = IdentityCompilationCache()
        compiled_first = cache.get_or_compile(
            project_root=str(self.project_root),
            profile_id="shared-default",
            user_home=str(self.home_root),
        )
        compiled_second = cache.get_or_compile(
            project_root=str(self.project_root),
            profile_id="shared-default",
            user_home=str(self.home_root),
        )
        self.assertEqual(cache.stats()["hits"], 1)
        self.assertEqual(compiled_first.rendered_text, compiled_second.rendered_text)

        memory_path = self.home_root / ".pinpals" / "identity" / "profiles" / "shared-default" / "MEMORY.md"
        _write(
            memory_path,
            "---\nversion: 1\nlast_updated: 2026-03-09T00:07:00Z\nschema: identity-doc@1\nprofile_id: shared-default\n---\nRemember to preserve existing behavior.\nA second durable memory exists now.\n",
        )

        compiled_third = cache.get_or_compile(
            project_root=str(self.project_root),
            profile_id="shared-default",
            user_home=str(self.home_root),
        )
        self.assertEqual(cache.stats()["misses"], 2)
        self.assertIn("A second durable memory exists now.", compiled_third.rendered_text)
        self.assertNotEqual(
            compiled_first.source_hashes[str(memory_path.resolve())],
            compiled_third.source_hashes[str(memory_path.resolve())],
        )

    def test_compile_identity_payload_returns_rendered_block_and_token_estimate(self) -> None:
        compiled = compile_identity_payload(
            project_root=str(self.project_root),
            profile_id="shared-default",
            user_home=str(self.home_root),
        )
        self.assertIn("## RULES", compiled.rendered_text)
        self.assertIn("## PROJECT", compiled.rendered_text)
        self.assertIn("## DREAMS", compiled.rendered_text)
        self.assertGreater(compiled.token_estimate, 0)
        self.assertEqual(
            [ref.category for ref in compiled.included_files],
            ["rules", "user", "project", "soul", "identity", "memory", "dreams"],
        )


if __name__ == "__main__":
    unittest.main()
