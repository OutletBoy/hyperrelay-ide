from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from server import agent_manager as agent_manager_module
from server.routes import identity as identity_routes
from server.routes.shared_state import state


class DummyHandler:
    def __init__(self, payload: dict | None = None) -> None:
        body = json.dumps(payload or {}).encode("utf-8")
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.status_code = None
        self.response_headers = []
        self.path = ""

    def send_response(self, code: int) -> None:
        self.status_code = code

    def send_header(self, name: str, value: str) -> None:
        self.response_headers.append((name, value))

    def end_headers(self) -> None:
        return None

    def json(self) -> dict:
        raw = self.wfile.getvalue().decode("utf-8")
        return json.loads(raw) if raw else {}


@pytest.fixture
def import_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    current_project = tmp_path / "current-project"
    source_project = tmp_path / "source-project"
    relay_dir = tmp_path / "relay"
    home_root = tmp_path / "home"
    current_project.mkdir(parents=True, exist_ok=True)
    source_project.mkdir(parents=True, exist_ok=True)
    relay_dir.mkdir(parents=True, exist_ok=True)
    home_root.mkdir(parents=True, exist_ok=True)

    _seed_current_workspace(home_root, current_project, relay_dir)
    _seed_source_project(source_project)

    monkeypatch.setenv("HOME", str(home_root))
    monkeypatch.setenv("USERPROFILE", str(home_root))
    monkeypatch.setenv("HOMEDRIVE", home_root.drive or "C:")
    monkeypatch.setenv("HOMEPATH", home_root.anchor.replace(home_root.drive, "") if home_root.drive else str(home_root))
    monkeypatch.setattr(state, "relay_dir", str(relay_dir), raising=False)
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(current_project), raising=False)
    monkeypatch.setattr(state, "get_project_id", lambda root: "t3-3-2-import", raising=False)
    monkeypatch.setattr(state, "tkinter_available", False, raising=False)
    # get_agent_manager() is a process-wide singleton that keeps the relay
    # dir of its FIRST caller. An earlier test file that created it (with its
    # own temp relay dir, or a mock) made the apply below look up agent-alpha
    # in the wrong roster -- passing alone, failing in the full suite
    # (testtiers). Start this test from no instance; monkeypatch restores it.
    monkeypatch.setattr(agent_manager_module, "_agent_manager_instance", None)

    return {
        "current_project": current_project,
        "source_project": source_project,
        "relay_dir": relay_dir,
        "home_root": home_root,
    }


def test_import_routes_pick_source_preview_and_apply_with_agent_binding(import_workspace: dict) -> None:
    pick_handler = DummyHandler({"source_project_path": str(import_workspace["source_project"])})
    assert identity_routes.handle_post(pick_handler, "/api/identity/profiles/import/pick-source") is True
    pick_payload = pick_handler.json()
    assert pick_handler.status_code == 200
    assert pick_payload["ok"] is True
    assert pick_payload["selected_project_path"] == str(import_workspace["source_project"].resolve())
    assert pick_payload["available_profiles"] == ["designer-kit"]

    preview_handler = DummyHandler(
        {
            "source_project_path": str(import_workspace["source_project"]),
            "source_profile_id": "designer-kit",
            "target_mode": "clone_and_bind",
            "target_profile_id": "designer-kit-local",
            "bind_agent_id": "agent-alpha",
        }
    )
    assert identity_routes.handle_post(preview_handler, "/api/identity/profiles/import/preview") is True
    preview_payload = preview_handler.json()
    assert preview_handler.status_code == 200
    assert preview_payload["ok"] is True
    assert preview_payload["preview"]["source_profile_id"] == "designer-kit"
    assert preview_payload["preview"]["source_profile_name"] == "Designer Kit"
    assert preview_payload["preview"]["target_profile_id"] == "designer-kit-local"
    assert preview_payload["preview"]["bind_agent_id"] == "agent-alpha"
    assert preview_payload["preview"]["warnings"] == []
    assert set(preview_payload["preview"]["files"].keys()) == {"soul", "identity", "memory"}
    assert "Design system specialist" in preview_payload["preview"]["files"]["identity"]["markdown_text"]
    assert preview_payload["preview"]["diffs"]["identity"]

    apply_handler = DummyHandler(
        {
            "source_project_path": str(import_workspace["source_project"]),
            "source_profile_id": "designer-kit",
            "target_mode": "clone_and_bind",
            "target_profile_id": "designer-kit-local",
            "bind_agent_id": "agent-alpha",
        }
    )
    assert identity_routes.handle_post(apply_handler, "/api/identity/profiles/import/apply") is True
    apply_payload = apply_handler.json()
    assert apply_handler.status_code == 200
    assert apply_payload["ok"] is True
    assert apply_payload["profile"]["id"] == "designer-kit-local"
    assert apply_payload["profile"]["source"] == "imported"
    assert apply_payload["binding"]["agent_id"] == "agent-alpha"
    assert apply_payload["binding"]["identity_profile_id"] == "designer-kit-local"

    imported_profile_dir = import_workspace["home_root"] / ".pinpals" / "identity" / "profiles" / "designer-kit-local"
    assert (imported_profile_dir / "SOUL.md").exists()
    assert (imported_profile_dir / "IDENTITY.md").read_text(encoding="utf-8").find("Design system specialist") != -1

    roster_payload = json.loads((import_workspace["relay_dir"] / "roster.json").read_text(encoding="utf-8"))
    bound_agent = next(agent for agent in roster_payload["agents"] if agent["id"] == "agent-alpha")
    assert bound_agent["identity_profile_id"] == "designer-kit-local"



def _seed_current_workspace(home_root: Path, current_project: Path, relay_dir: Path) -> None:
    shared_dir = home_root / ".pinpals" / "identity" / "shared"
    default_profile_dir = home_root / ".pinpals" / "identity" / "profiles" / "shared-default"
    _write(shared_dir / "RULES.md", "---\nversion: 1\nlast_updated: 2026-03-10T17:00:00Z\nschema: identity-doc@1\n---\nCurrent workspace rules.\n")
    _write(shared_dir / "USER.md", "---\nversion: 1\nlast_updated: 2026-03-10T17:01:00Z\nschema: identity-doc@1\n---\nCurrent workspace user.\n")
    _write(shared_dir / "DREAMS.md", _dreams_markdown("Keep settings cohesive."))
    _write(default_profile_dir / "SOUL.md", _profile_markdown("shared-default", "Soul", "Default soul."))
    _write(default_profile_dir / "IDENTITY.md", _profile_markdown("shared-default", "Identity", "Default identity."))
    _write(default_profile_dir / "MEMORY.md", _profile_markdown("shared-default", "Memory", "Default memory."))
    registry_payload = {
        "version": 1,
        "profiles": [
            {
                "id": "shared-default",
                "name": "Shared Default",
                "description": "Current workspace default.",
                "scope": "global",
                "source": "native",
                "paths": {
                    "soul": "profiles/shared-default/SOUL.md",
                    "identity": "profiles/shared-default/IDENTITY.md",
                    "memory": "profiles/shared-default/MEMORY.md",
                },
            }
        ],
    }
    _write(home_root / ".pinpals" / "identity" / "profile_registry.json", json.dumps(registry_payload, indent=2))

    soul_payload = {
        "version": "1.0",
        "updated_at": "2026-03-10T17:02:00Z",
        "project": {
            "name": "Current Project",
            "type": "HyperRelay workspace",
            "primary_language": "Python",
            "frameworks": ["Flask"],
        },
        "facts": ["Current project for import verification"],
        "do_not_repeat": ["Never bypass import preview"],
        "preferences": {"review": "strict"},
    }
    _write(current_project / ".hyperrelay" / "soul.json", json.dumps(soul_payload, indent=2))

    roster_payload = {
        "active_agent_id": "agent-alpha",
        "active_role_id": "default",
        "agents": [
            {
                "id": "agent-alpha",
                "name": "Agent Alpha",
                "provider": "google",
                "model": "gemini-2.5-pro",
                "api_key": "test-alpha",
                "slug": "alpha",
                "enabled": True,
                "identity_profile_id": "shared-default",
                "parameters": {},
            }
        ],
    }
    config_payload = {
        "identity": {
            "enabled": True,
            "use_legacy_soul_fallback": True,
            "dreams_enabled": True,
        },
        "heartbeat": {
            "enabled": True,
            "interval_minutes": 15,
            "task_dispatch_enabled": False,
        },
    }
    _write(relay_dir / "roster.json", json.dumps(roster_payload, indent=2))
    _write(relay_dir / "config.json", json.dumps(config_payload, indent=2))


def _seed_source_project(source_project: Path) -> None:
    source_identity_root = source_project / ".pinpals" / "identity"
    source_profile_dir = source_identity_root / "profiles" / "designer-kit"
    _write(source_profile_dir / "SOUL.md", _profile_markdown("designer-kit", "Soul", "Think in components and design systems."))
    _write(source_profile_dir / "IDENTITY.md", _profile_markdown("designer-kit", "Identity", "Design system specialist and premium UI curator."))
    _write(source_profile_dir / "MEMORY.md", _profile_markdown("designer-kit", "Memory", "Prefers reusable settings modules over monoliths."))
    registry_payload = {
        "version": 1,
        "profiles": [
            {
                "id": "designer-kit",
                "name": "Designer Kit",
                "description": "Premium UI profile from another project.",
                "scope": "project_export",
                "source": "native",
                "paths": {
                    "soul": "profiles/designer-kit/SOUL.md",
                    "identity": "profiles/designer-kit/IDENTITY.md",
                    "memory": "profiles/designer-kit/MEMORY.md",
                },
            }
        ],
    }
    _write(source_identity_root / "profile_registry.json", json.dumps(registry_payload, indent=2))


def _profile_markdown(profile_id: str, title: str, body: str) -> str:
    return (
        "---\n"
        "version: 1\n"
        "last_updated: 2026-03-10T17:03:00Z\n"
        "schema: identity-doc@1\n"
        f"profile_id: {profile_id}\n"
        "contributors:\n"
        "  - user\n"
        "---\n\n"
        f"# {title}\n\n"
        f"{body}\n"
    )


def _dreams_markdown(mission: str) -> str:
    return (
        "---\n"
        "version: 1\n"
        "last_updated: 2026-03-10T17:04:00Z\n"
        "contributors:\n"
        "  - user\n"
        "schema: dreams_v1\n"
        "---\n\n"
        "# Dreams & Aspirations\n\n"
        "## Mission\n"
        f"{mission}\n\n"
        "## Technical North Stars\n"
        "- Verified imports\n\n"
        "## Quality Standards\n"
        "- No blind activation\n\n"
        "## Product Vision\n"
        "- Modular premium settings\n\n"
        "## Inspirations\n"
        "- Windsurf-class polish\n"
    )


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
