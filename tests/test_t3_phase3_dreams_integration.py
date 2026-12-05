from __future__ import annotations

import io
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from server.engine.identity import SharedDreamsRequiresV2Error, load_dreams_audit_entries, load_or_init_dreams
from server.engine.llm_bridge import LLMBridge
from server.routes import agents_chat, dreams as dreams_routes
from server.routes.one_engine import OLD_ENGINE_REMOVED
from server.routes.shared_state import state

DEFAULT_PROFILE_ID = "shared-default"
DREAMS_MISSION = "Ship shared-dreams aligned outcomes."


class DummyHandler:
    def __init__(self, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.status_code = None
        self.response_headers = []

    def send_response(self, code: int) -> None:
        self.status_code = code

    def send_header(self, name: str, value: str) -> None:
        self.response_headers.append((name, value))

    def end_headers(self) -> None:
        return None


class StubAgentManager:
    def __init__(self, agent: dict) -> None:
        self._agent = agent

    def reload(self) -> None:
        return None

    def get_agent(self, agent_id: str):
        if agent_id == self._agent["id"]:
            return self._agent
        return None

    def get_active_agent(self):
        return self._agent


class StubRouteHandler:
    def __init__(self, agent: dict) -> None:
        self._agent = agent
        self.workspace_dir = None

    def set_workspace_dir(self, workspace_dir: str) -> None:
        self.workspace_dir = workspace_dir

    def get_prompt_preflight(self, data: dict) -> dict:
        prompt_version = data.get("prompt_version") or "v1"
        return {
            "effective_prompt_version": prompt_version,
            "prompt_version_source": "override",
            "deprecated": prompt_version != "v2",
            "origin": f"/api/agent/v1/chat | PromptVersion: {prompt_version} | Source: override",
            "request": SimpleNamespace(agent_config=self._agent),
        }

    def handle_chat(self, data: dict):
        yield "event: done\ndata: {}\n\n"


@contextmanager
def _temporary_home(home_root: Path):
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


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _dreams_markdown(mission: str = DREAMS_MISSION) -> str:
    return (
        "---\n"
        "version: 1\n"
        "last_updated: 2026-03-09T02:00:00Z\n"
        "contributors:\n"
        "  - user\n"
        "schema: dreams_v1\n"
        "---\n\n"
        "# Dreams & Aspirations\n\n"
        "## Mission\n"
        f"{mission}\n\n"
        "## Technical North Stars\n"
        "- Typed Dreams storage\n"
        "- V2-only prompt wiring\n\n"
        "## Quality Standards\n"
        "- Hard 501 on legacy prompt paths\n"
        "- Audit every Dreams mutation\n\n"
        "## Product Vision\n"
        "- Shared direction across agents\n\n"
        "## Inspirations\n"
        "- Windsurf-class relay clarity\n"
    )


def _seed_identity_tree(home_root: Path, project_root: Path) -> None:
    shared_dir = home_root / ".pinpals" / "identity" / "shared"
    profile_dir = home_root / ".pinpals" / "identity" / "profiles" / DEFAULT_PROFILE_ID
    project_identity_dir = project_root / ".pinpals" / "identity"
    _write(shared_dir / "RULES.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:30:00Z\nschema: identity-doc@1\n---\nDreams tests use strict production rules.\n")
    _write(shared_dir / "USER.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:31:00Z\nschema: identity-doc@1\n---\nThe user prefers clinical answers.\n")
    _write(shared_dir / "DREAMS.md", _dreams_markdown())
    _write(profile_dir / "SOUL.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:32:00Z\nschema: identity-doc@1\nprofile_id: shared-default\n---\nStay surgical and deterministic.\n")
    _write(profile_dir / "IDENTITY.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:33:00Z\nschema: identity-doc@1\nprofile_id: shared-default\n---\nYou are the shared-default verifier identity.\n")
    _write(profile_dir / "MEMORY.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:34:00Z\nschema: identity-doc@1\nprofile_id: shared-default\n---\nKeep Shared Dreams active only on V2.\n")
    _write(project_identity_dir / "PROJECT.md", "---\nversion: 1\nlast_updated: 2026-03-09T01:35:00Z\nschema: identity-doc@1\n---\nDreams verifier workspace.\n")
    registry_payload = {
        "version": 1,
        "profiles": [
            {
                "id": DEFAULT_PROFILE_ID,
                "name": "Shared Default",
                "description": "Verifier profile.",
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


def _seed_relay(relay_dir: Path) -> dict:
    relay_dir.mkdir(parents=True, exist_ok=True)
    agent = {
        "id": "dreams-agent",
        "name": "Dreams Agent",
        "provider": "google",
        "model": "gemini-2.5-flash",
        "api_key": "test-key",
        "slug": "dreams",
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
                    "enabled": True,
                    "use_legacy_soul_fallback": True,
                    "dreams_enabled": True,
                },
            },
            indent=2,
        ),
    )
    return agent


def _build_prompt(agent: dict, relay_dir: Path, project_root: Path, prompt_version: str) -> tuple[str, dict]:
    bridge = LLMBridge(
        agent_config=agent,
        relay_dir=str(relay_dir),
        project_root=str(project_root),
        chat_file="dreams-test.json",
    )
    prompt = bridge._build_system_prompt(
        {
            "prompt_version": prompt_version,
            "user_message": "Verify Shared Dreams integration.",
        }
    )
    return prompt, getattr(bridge, "_last_injection_report", {}) or {}


@pytest.fixture
def dreams_workspace(tmp_path):
    home_root = tmp_path / "home"
    project_root = tmp_path / "project"
    relay_dir = tmp_path / "relay"
    chats_dir = relay_dir / "chats"
    home_root.mkdir()
    project_root.mkdir()
    relay_dir.mkdir()
    chats_dir.mkdir()
    return {
        "home_root": home_root,
        "project_root": project_root,
        "relay_dir": relay_dir,
        "chats_dir": chats_dir,
    }


def test_dreams_store_saves_and_rolls_back(dreams_workspace):
    with _temporary_home(dreams_workspace["home_root"]):
        initial = load_or_init_dreams()
        updated = load_or_init_dreams()
        assert updated.content_hash == initial.content_hash
        from server.engine.identity import save_dreams_markdown, rollback_dreams

        save_result = save_dreams_markdown(
            _dreams_markdown("Protect the V2 path."),
            expected_hash=initial.content_hash,
        )
        assert save_result.changed is True
        assert save_result.document.compiled.document.mission == "Protect the V2 path."
        audit_entries = load_dreams_audit_entries()
        assert len(audit_entries) == 1

        rollback_result = rollback_dreams(audit_entries[0]["ts"])
        assert rollback_result.document.compiled.document.mission == initial.compiled.document.mission
        assert len(load_dreams_audit_entries()) == 2


def test_default_dreams_with_identity_disabled_the_old_chat_route_is_refused_plainly(dreams_workspace, monkeypatch):
    with _temporary_home(dreams_workspace["home_root"]):
        _seed_identity_tree(dreams_workspace["home_root"], dreams_workspace["project_root"])
        dreams_path = dreams_workspace["home_root"] / ".pinpals" / "identity" / "shared" / "DREAMS.md"
        dreams_path.unlink()
        agent = _seed_relay(dreams_workspace["relay_dir"])

        config_path = dreams_workspace["relay_dir"] / "config.json"
        config_payload = json.loads(config_path.read_text(encoding="utf-8"))
        config_payload["identity"]["enabled"] = False
        config_path.write_text(json.dumps(config_payload, indent=2), encoding="utf-8")

        initial = load_or_init_dreams()
        assert initial.compiled.document.mission != DREAMS_MISSION

        monkeypatch.setattr(state, "relay_dir", str(dreams_workspace["relay_dir"]), raising=False)
        monkeypatch.setattr(state, "chats_dir", str(dreams_workspace["chats_dir"]), raising=False)
        monkeypatch.setattr(state, "get_active_project_root", lambda: str(dreams_workspace["project_root"]), raising=False)
        monkeypatch.setattr(state, "get_project_id", lambda project_root: "dreams-workspace", raising=False)
        monkeypatch.setattr(state, "get_workspace_dir", lambda project_id: str(dreams_workspace["relay_dir"] / "workspaces" / project_id), raising=False)
        monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir: StubAgentManager(agent), raising=False)
        monkeypatch.setattr(state, "get_feature_flags", lambda relay_dir: SimpleNamespace(is_agentic_enabled=lambda: True), raising=False)
        reached = []
        monkeypatch.setattr(
            state,
            "create_route_handler",
            lambda project_root, relay_dir, chats_dir: reached.append(1) or StubRouteHandler(agent),
            raising=False,
        )

        # oneengine-a: this send used to run on the old engine (200). The old route is closed: it
        # answers the plain refusal (never a Dreams error, never silence) and no old-engine turn runs.
        chat_handler = DummyHandler(
            {
                "message": "The default Dreams template should stay inert.",
                "prompt_version": "v2",
                "chat": "dreams-default-guard.json",
                "agent_id": agent["id"],
            }
        )
        assert agents_chat.handle_post(chat_handler, "/api/agent/v1/chat") is True
        chat_payload = json.loads(chat_handler.wfile.getvalue().decode("utf-8"))
        assert chat_handler.status_code == 410
        assert chat_payload["error"] == OLD_ENGINE_REMOVED and chat_payload["code"] == "old_engine_removed"
        assert reached == [], "the old engine's route handler was reached"


def test_llm_bridge_injects_dreams_only_on_v2_and_blocks_v1(dreams_workspace):
    with _temporary_home(dreams_workspace["home_root"]):
        _seed_identity_tree(dreams_workspace["home_root"], dreams_workspace["project_root"])
        agent = _seed_relay(dreams_workspace["relay_dir"])

        v2_prompt, v2_injection_report = _build_prompt(agent, dreams_workspace["relay_dir"], dreams_workspace["project_root"], "v2")
        assert "[DREAMS]" in v2_prompt
        assert DREAMS_MISSION in v2_prompt
        assert v2_injection_report.get("dreams", {}).get("requested") is True

        with pytest.raises(SharedDreamsRequiresV2Error):
            _build_prompt(agent, dreams_workspace["relay_dir"], dreams_workspace["project_root"], "v1")


def test_dreams_routes_and_the_old_agent_chat_route_refused(dreams_workspace, monkeypatch):
    with _temporary_home(dreams_workspace["home_root"]):
        _seed_identity_tree(dreams_workspace["home_root"], dreams_workspace["project_root"])
        agent = _seed_relay(dreams_workspace["relay_dir"])

        monkeypatch.setattr(state, "relay_dir", str(dreams_workspace["relay_dir"]), raising=False)
        monkeypatch.setattr(state, "chats_dir", str(dreams_workspace["chats_dir"]), raising=False)
        monkeypatch.setattr(state, "get_active_project_root", lambda: str(dreams_workspace["project_root"]), raising=False)
        monkeypatch.setattr(state, "get_project_id", lambda project_root: "dreams-workspace", raising=False)
        monkeypatch.setattr(state, "get_workspace_dir", lambda project_id: str(dreams_workspace["relay_dir"] / "workspaces" / project_id), raising=False)
        monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir: StubAgentManager(agent), raising=False)
        monkeypatch.setattr(state, "get_feature_flags", lambda relay_dir: SimpleNamespace(is_agentic_enabled=lambda: True), raising=False)
        reached = []
        monkeypatch.setattr(
            state,
            "create_route_handler",
            lambda project_root, relay_dir, chats_dir: reached.append(1) or StubRouteHandler(agent),
            raising=False,
        )

        get_handler = DummyHandler({})
        assert dreams_routes.handle_get(get_handler, "/api/dreams", {}) is True
        dreams_payload = json.loads(get_handler.wfile.getvalue().decode("utf-8"))
        assert get_handler.status_code == 200
        assert dreams_payload["compiled"]["mission"] == DREAMS_MISSION

        ai_handler = DummyHandler(
            {
                "actor": "ai",
                "expected_hash": dreams_payload["hash"],
                "markdown_text": _dreams_markdown("AI should be blocked."),
            }
        )
        assert dreams_routes.handle_post(ai_handler, "/api/dreams") is True
        ai_payload = json.loads(ai_handler.wfile.getvalue().decode("utf-8"))
        assert ai_handler.status_code == 403
        assert ai_payload["error"] == "forbidden"

        chat_handler = DummyHandler(
            {
                "message": "Try the Dreams prompt path.",
                "prompt_version": "v1",
                "chat": "dreams-chat.json",
                "agent_id": agent["id"],
            }
        )
        # oneengine-a: before, the old route ran a Dreams preflight and refused a v1 prompt with 501.
        # The whole old route is now closed: the plain refusal comes first, for any prompt version,
        # and no old-engine preflight or turn runs.
        assert agents_chat.handle_post(chat_handler, "/api/agent/v1/chat") is True
        chat_payload = json.loads(chat_handler.wfile.getvalue().decode("utf-8"))
        assert chat_handler.status_code == 410
        assert chat_payload["ok"] is False
        assert chat_payload["error"] == OLD_ENGINE_REMOVED
        assert chat_payload["engine"] == "rebuild"
        assert reached == [], "the old engine's preflight or turn was reached"
