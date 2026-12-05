from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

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
def identity_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    project_root = tmp_path / "project"
    relay_dir = tmp_path / "relay"
    home_root = tmp_path / "home"
    project_root.mkdir(parents=True, exist_ok=True)
    relay_dir.mkdir(parents=True, exist_ok=True)
    home_root.mkdir(parents=True, exist_ok=True)

    _seed_home_identity(home_root)
    _seed_project_legacy_soul(project_root)
    _seed_relay(relay_dir)

    monkeypatch.setenv("HOME", str(home_root))
    monkeypatch.setenv("USERPROFILE", str(home_root))
    monkeypatch.setenv("HOMEDRIVE", home_root.drive or "C:")
    monkeypatch.setenv("HOMEPATH", home_root.anchor.replace(home_root.drive, "") if home_root.drive else str(home_root))
    monkeypatch.setattr(state, "relay_dir", str(relay_dir), raising=False)
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(project_root), raising=False)
    monkeypatch.setattr(state, "get_project_id", lambda root: "t3-3-2-routes", raising=False)

    return {
        "project_root": project_root,
        "relay_dir": relay_dir,
        "home_root": home_root,
    }


def test_profile_routes_list_detail_create_clone_and_document_save(identity_workspace: dict) -> None:
    list_handler = DummyHandler()
    assert identity_routes.handle_get(list_handler, "/api/identity/profiles", {}) is True
    list_payload = list_handler.json()
    assert list_handler.status_code == 200
    assert list_payload["ok"] is True
    shared_profile = next(profile for profile in list_payload["profiles"] if profile["id"] == "shared-default")
    assert shared_profile["bound_agent_count"] == 2
    assert shared_profile["source"] == "native"
    assert shared_profile["updated_at"]

    detail_handler = DummyHandler()
    assert identity_routes.handle_get(detail_handler, "/api/identity/profiles/shared-default", {}) is True
    detail_payload = detail_handler.json()
    assert detail_handler.status_code == 200
    assert detail_payload["ok"] is True
    assert detail_payload["profile"]["id"] == "shared-default"
    assert "Stay surgical and deterministic." in detail_payload["profile"]["documents"]["soul"]["markdown_text"]

    create_handler = DummyHandler(
        {
            "profile_id": "ux-premium",
            "name": "UX Premium",
            "description": "Premium settings experiments",
        }
    )
    assert identity_routes.handle_post(create_handler, "/api/identity/profiles/create") is True
    create_payload = create_handler.json()
    assert create_handler.status_code == 200
    assert create_payload["ok"] is True
    assert create_payload["profile"]["id"] == "ux-premium"
    assert create_payload["profile"]["source"] == "native"
    assert (identity_workspace["home_root"] / ".pinpals" / "identity" / "profiles" / "ux-premium" / "SOUL.md").exists()

    save_handler = DummyHandler(
        {
            "profile_id": "ux-premium",
            "category": "identity",
            "expected_hash": create_payload["profile"]["documents"]["identity"]["hash"],
            "markdown_text": _profile_document_markdown(
                profile_id="ux-premium",
                title="Identity",
                body="You are the premium settings profile.",
            ),
        }
    )
    assert identity_routes.handle_post(save_handler, "/api/identity/profiles/document") is True
    save_payload = save_handler.json()
    assert save_handler.status_code == 200
    assert save_payload["ok"] is True
    assert save_payload["document"]["category"] == "identity"
    assert "premium settings profile" in save_payload["document"]["markdown_text"]

    saved_detail_handler = DummyHandler()
    assert identity_routes.handle_get(saved_detail_handler, "/api/identity/profiles/ux-premium", {}) is True
    saved_detail_payload = saved_detail_handler.json()
    assert saved_detail_payload["profile"]["documents"]["identity"]["markdown_text"].endswith("premium settings profile.\n")

    clone_handler = DummyHandler(
        {
            "source_profile_id": "shared-default",
            "target_profile_id": "ux-premium-clone",
            "name": "UX Premium Clone",
            "description": "Cloned from shared-default",
        }
    )
    assert identity_routes.handle_post(clone_handler, "/api/identity/profiles/clone") is True
    clone_payload = clone_handler.json()
    assert clone_handler.status_code == 200
    assert clone_payload["ok"] is True
    assert clone_payload["profile"]["id"] == "ux-premium-clone"
    assert clone_payload["profile"]["source"] == "cloned"
    assert "profile_id: ux-premium-clone" in clone_payload["profile"]["documents"]["soul"]["markdown_text"]


def test_project_and_dreams_routes_bridge_existing_storage(identity_workspace: dict) -> None:
    project_get_handler = DummyHandler()
    assert identity_routes.handle_get(project_get_handler, "/api/identity/project", {}) is True
    project_payload = project_get_handler.json()
    assert project_get_handler.status_code == 200
    assert project_payload["ok"] is True
    assert project_payload["project"]["name"] == "HyperRelay"
    assert project_payload["project"]["frameworks"] == ["Flask", "Electron", "SQLite"]
    assert project_payload["hash"]
    assert project_payload["storage_path"].endswith("PROJECT.md")

    project_post_handler = DummyHandler(
        {
            "expected_hash": project_payload["hash"],
            "project": {
                "name": "HyperRelay Prime",
                "type": "AI IDE",
                "primary_language": "Python 3.12",
                "frameworks": ["Flask", "Electron", "SQLite", "TailwindCSS"],
                "facts": [
                    "Project codename is Hyper Relay",
                    "Premium settings UI is live",
                ],
            },
        }
    )
    assert identity_routes.handle_post(project_post_handler, "/api/identity/project") is True
    project_post_payload = project_post_handler.json()
    assert project_post_handler.status_code == 200
    assert project_post_payload["ok"] is True
    assert project_post_payload["project"]["name"] == "HyperRelay Prime"
    assert "TailwindCSS" in project_post_payload["project"]["frameworks"]

    project_doc = (identity_workspace["project_root"] / ".pinpals" / "identity" / "PROJECT.md").read_text(encoding="utf-8")
    assert "project_name: HyperRelay Prime" in project_doc
    assert "Premium settings UI is live" in project_doc

    soul_payload = json.loads((identity_workspace["project_root"] / ".hyperrelay" / "soul.json").read_text(encoding="utf-8"))
    assert soul_payload["project"]["name"] == "HyperRelay Prime"
    assert soul_payload["project"]["primary_language"] == "Python 3.12"

    dreams_get_handler = DummyHandler()
    assert identity_routes.handle_get(dreams_get_handler, "/api/identity/dreams", {}) is True
    dreams_payload = dreams_get_handler.json()
    assert dreams_get_handler.status_code == 200
    assert dreams_payload["ok"] is True
    assert dreams_payload["compiled"]["mission"] == "Ship premium settings without regressions."

    dreams_post_handler = DummyHandler(
        {
            "actor": "user",
            "expected_hash": dreams_payload["hash"],
            "markdown_text": _dreams_markdown("Ship premium settings with profile import parity."),
            "reason": "Route bridge verification",
        }
    )
    assert identity_routes.handle_post(dreams_post_handler, "/api/identity/dreams") is True
    dreams_post_payload = dreams_post_handler.json()
    assert dreams_post_handler.status_code == 200
    assert dreams_post_payload["ok"] is True
    assert dreams_post_payload["compiled"]["mission"] == "Ship premium settings with profile import parity."


def _seed_home_identity(home_root: Path) -> None:
    shared_dir = home_root / ".pinpals" / "identity" / "shared"
    profile_dir = home_root / ".pinpals" / "identity" / "profiles" / "shared-default"

    _write(shared_dir / "RULES.md", "---\nversion: 1\nlast_updated: 2026-03-10T16:00:00Z\nschema: identity-doc@1\n---\nHonor the premium settings rollout contract.\n")
    _write(shared_dir / "USER.md", "---\nversion: 1\nlast_updated: 2026-03-10T16:01:00Z\nschema: identity-doc@1\n---\nThe user prefers surgical edits.\n")
    _write(shared_dir / "DREAMS.md", _dreams_markdown("Ship premium settings without regressions."))
    _write(profile_dir / "SOUL.md", _profile_document_markdown("shared-default", "Soul", "Stay surgical and deterministic."))
    _write(profile_dir / "IDENTITY.md", _profile_document_markdown("shared-default", "Identity", "You are the shared-default profile."))
    _write(profile_dir / "MEMORY.md", _profile_document_markdown("shared-default", "Memory", "Remember the premium settings rollout.", schema="identity-doc@1"))

    registry_payload = {
        "version": 1,
        "profiles": [
            {
                "id": "shared-default",
                "name": "Shared Default",
                "description": "Baseline verifier profile.",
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


def _seed_project_legacy_soul(project_root: Path) -> None:
    soul_payload = {
        "version": "1.0",
        "updated_at": "2026-03-10T16:02:00Z",
        "project": {
            "name": "HyperRelay",
            "type": "AI IDE",
            "primary_language": "Python 3.11",
            "frameworks": ["Flask", "Electron", "SQLite"],
        },
        "facts": [
            "Project codename is Hyper Relay",
            "The premium settings UI is the next milestone",
        ],
        "do_not_repeat": ["Never bypass verification."],
        "preferences": {"communication": "clinical"},
    }
    _write(project_root / ".hyperrelay" / "soul.json", json.dumps(soul_payload, indent=2))


def _seed_relay(relay_dir: Path) -> None:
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
            },
            {
                "id": "agent-beta",
                "name": "Agent Beta",
                "provider": "anthropic",
                "model": "claude-sonnet-4.5",
                "api_key": "test-beta",
                "slug": "beta",
                "enabled": True,
                "identity_profile_id": "shared-default",
                "parameters": {},
            },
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
            "interval_minutes": 10,
            "task_dispatch_enabled": True,
        },
    }
    _write(relay_dir / "roster.json", json.dumps(roster_payload, indent=2))
    _write(relay_dir / "config.json", json.dumps(config_payload, indent=2))


def _profile_document_markdown(profile_id: str, title: str, body: str, schema: str = "identity-doc@1") -> str:
    return (
        "---\n"
        "version: 1\n"
        "last_updated: 2026-03-10T16:03:00Z\n"
        f"schema: {schema}\n"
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
        "last_updated: 2026-03-10T16:04:00Z\n"
        "contributors:\n"
        "  - user\n"
        "schema: dreams_v1\n"
        "---\n\n"
        "# Dreams & Aspirations\n\n"
        "## Mission\n"
        f"{mission}\n\n"
        "## Technical North Stars\n"
        "- Profile-backed settings UX\n"
        "- Cross-project import preview\n\n"
        "## Quality Standards\n"
        "- Tests before edits\n"
        "- No dead controls\n\n"
        "## Product Vision\n"
        "- Premium settings center\n\n"
        "## Inspirations\n"
        "- Windsurf-class tooling\n"
    )


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
