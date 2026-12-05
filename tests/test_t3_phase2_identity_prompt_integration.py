from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterator

from server.agent_manager import AgentManager
from server.engine.llm_bridge import LLMBridge
from server.engine.soul import SoulLoader


DEFAULT_PROFILE_ID = "shared-default"
COMPILED_RULES_MARKER = "Phase2 shared rules apply globally."
COMPILED_IDENTITY_MARKER = "You are the Phase2 bound identity profile."
LEGACY_MARKER = "Legacy Soul Project"


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


@contextmanager
def _temporary_home(home_root: Path) -> Iterator[None]:
    keys = ["HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH"]
    original = {key: os.environ.get(key) for key in keys}
    os.environ["HOME"] = str(home_root)
    os.environ["USERPROFILE"] = str(home_root)
    os.environ["HOMEDRIVE"] = home_root.drive or "C:"
    os.environ["HOMEPATH"] = home_root.anchor.replace(home_root.drive, "") if home_root.drive else str(home_root)
    try:
        yield
    finally:
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _seed_identity_tree(home_root: Path, project_root: Path) -> None:
    shared_dir = home_root / ".pinpals" / "identity" / "shared"
    profile_dir = home_root / ".pinpals" / "identity" / "profiles" / DEFAULT_PROFILE_ID
    project_identity_dir = project_root / ".pinpals" / "identity"

    _write(shared_dir / "RULES.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:30:00Z\nschema: identity-doc@1\n---\nPhase2 shared rules apply globally.\n")
    _write(shared_dir / "USER.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:31:00Z\nschema: identity-doc@1\n---\nThe user prefers terse, production-grade answers.\n")
    _write(profile_dir / "SOUL.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:32:00Z\nschema: identity-doc@1\nprofile_id: shared-default\n---\nStay surgical and deterministic.\n")
    _write(profile_dir / "IDENTITY.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:33:00Z\nschema: identity-doc@1\nprofile_id: shared-default\n---\nYou are the Phase2 bound identity profile.\n")
    _write(profile_dir / "MEMORY.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:34:00Z\nschema: identity-doc@1\nprofile_id: shared-default\n---\nPhase2 persistent memory must survive profile binding.\n")
    _write(shared_dir / "DREAMS.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:35:00Z\nschema: identity-doc@1\n---\nShared dreams remain visible.\n")
    _write(project_identity_dir / "PROJECT.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:36:00Z\nschema: identity-doc@1\n---\nThis project is the Phase2 verifier workspace.\n")

    registry_payload = {
        "version": 1,
        "profiles": [
            {
                "id": DEFAULT_PROFILE_ID,
                "name": "Shared Default",
                "description": "Verifier default profile.",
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
    _write(home_root / ".pinpals" / "identity" / "profile_registry.json", json.dumps(registry_payload, indent=2))


def _seed_legacy_soul(project_root: Path) -> None:
    SoulLoader(str(project_root)).save(
        {
            "version": "1.0",
            "project": {
                "name": LEGACY_MARKER,
                "type": "LegacyVerifier",
                "primary_language": "Python",
            },
            "facts": ["Legacy soul fallback is active."],
            "do_not_repeat": ["Do not lose the old safety net."],
            "preferences": {"style": "legacy"},
        }
    )


def _seed_relay(relay_dir: Path, *, identity_enabled: bool, use_legacy_identity: bool = False) -> Dict[str, str]:
    relay_dir.mkdir(parents=True, exist_ok=True)
    agent = {
        "id": "phase2-agent",
        "name": "Phase2 Agent",
        "provider": "google",
        "model": "gemini-2.5-flash",
        "api_key": "test-key",
        "slug": "phase2",
        "enabled": True,
        "identity_profile_id": DEFAULT_PROFILE_ID,
        "parameters": {},
    }
    _write(
        relay_dir / "roster.json",
        json.dumps(
            {
                "active_agent_id": agent["id"],
                "active_role_id": "default",
                "agents": [agent],
            },
            indent=2,
        ),
    )
    _write(
        relay_dir / "config.json",
        json.dumps(
            {
                "use_agentic_core": True,
                "identity": {
                    "enabled": identity_enabled,
                    "use_legacy_soul_fallback": True,
                    "dreams_enabled": False,
                },
                "use_legacy_identity": use_legacy_identity,
            },
            indent=2,
        ),
    )
    return agent


def _build_prompt(agent: Dict[str, str], relay_dir: Path, project_root: Path, prompt_version: str) -> tuple[str, dict]:
    bridge = LLMBridge(
        agent_config=agent,
        relay_dir=str(relay_dir),
        project_root=str(project_root),
        chat_file="phase2-test.json",
    )
    prompt = bridge._build_system_prompt(
        {
            "prompt_version": prompt_version,
            "user_message": "Verify Phase 2 identity prompt integration.",
        }
    )
    return prompt, getattr(bridge, "_last_identity_report", {}) or {}


class TestT3Phase2IdentityPromptIntegration(unittest.TestCase):
    def test_agent_manager_defaults_and_backfills_identity_profile_id(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t3_phase2_agents_") as temp_dir:
            relay_dir = Path(temp_dir) / "relay"
            relay_dir.mkdir(parents=True, exist_ok=True)
            manager = AgentManager(str(relay_dir))

            ok, message = manager.add_agent(
                {
                    "id": "agent-1",
                    "name": "Agent One",
                    "provider": "google",
                    "model": "gemini-2.5-flash",
                    "api_key": "test-key",
                }
            )
            self.assertTrue(ok, message)
            self.assertEqual(
                manager.get_agent("agent-1").get("identity_profile_id"),
                DEFAULT_PROFILE_ID,
            )

            roster_path = relay_dir / "roster.json"
            roster_payload = json.loads(roster_path.read_text(encoding="utf-8"))
            del roster_payload["agents"][0]["identity_profile_id"]
            _write(roster_path, json.dumps(roster_payload, indent=2))

            manager.reload()
            self.assertEqual(
                manager.get_agent("agent-1").get("identity_profile_id"),
                DEFAULT_PROFILE_ID,
            )

    def test_llm_bridge_uses_compiled_identity_when_enabled(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t3_phase2_prompt_") as temp_dir:
            root = Path(temp_dir)
            home_root = root / "home"
            project_root = root / "workspace"
            relay_dir = root / "relay"
            home_root.mkdir(parents=True, exist_ok=True)
            project_root.mkdir(parents=True, exist_ok=True)

            with _temporary_home(home_root):
                _seed_identity_tree(home_root, project_root)
                _seed_legacy_soul(project_root)
                agent = _seed_relay(relay_dir, identity_enabled=True)

                v1_prompt, v1_report = _build_prompt(agent, relay_dir, project_root, "v1")
                v2_prompt, v2_report = _build_prompt(agent, relay_dir, project_root, "v2")

                self.assertIn(COMPILED_RULES_MARKER, v1_prompt)
                self.assertIn(COMPILED_IDENTITY_MARKER, v1_prompt)
                self.assertIn(COMPILED_RULES_MARKER, v2_prompt)
                self.assertIn(COMPILED_IDENTITY_MARKER, v2_prompt)
                self.assertNotIn(LEGACY_MARKER, v1_prompt)
                self.assertNotIn(LEGACY_MARKER, v2_prompt)
                self.assertEqual(v1_report.get("mode"), "compiled")
                self.assertEqual(v2_report.get("profile_id"), DEFAULT_PROFILE_ID)
                self.assertGreaterEqual(len(v2_report.get("included_files", [])), 6)

    def test_llm_bridge_preserves_legacy_fallback_paths(self) -> None:
        with tempfile.TemporaryDirectory(prefix="t3_phase2_fallback_") as temp_dir:
            root = Path(temp_dir)
            home_root = root / "home"
            project_root = root / "workspace"
            relay_dir = root / "relay"
            home_root.mkdir(parents=True, exist_ok=True)
            project_root.mkdir(parents=True, exist_ok=True)

            with _temporary_home(home_root):
                _seed_identity_tree(home_root, project_root)
                _seed_legacy_soul(project_root)
                agent = _seed_relay(relay_dir, identity_enabled=True)

                _write(home_root / ".pinpals" / "identity" / "profile_registry.json", "{broken json")
                fallback_prompt, fallback_report = _build_prompt(agent, relay_dir, project_root, "v1")
                self.assertIn(LEGACY_MARKER, fallback_prompt)
                self.assertEqual(fallback_report.get("mode"), "legacy")
                self.assertTrue(fallback_report.get("used_legacy_fallback"))
                self.assertEqual(fallback_report.get("source"), "compile_error")

                _seed_identity_tree(home_root, project_root)
                agent = _seed_relay(relay_dir, identity_enabled=True, use_legacy_identity=True)
                explicit_legacy_prompt, explicit_legacy_report = _build_prompt(agent, relay_dir, project_root, "v2")
                self.assertIn(LEGACY_MARKER, explicit_legacy_prompt)
                self.assertNotIn(COMPILED_IDENTITY_MARKER, explicit_legacy_prompt)
                self.assertEqual(explicit_legacy_report.get("source"), "use_legacy_identity")


if __name__ == "__main__":
    unittest.main()
