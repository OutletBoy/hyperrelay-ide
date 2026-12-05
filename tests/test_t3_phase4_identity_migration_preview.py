from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from server.engine.identity import apply_legacy_migration_preview, build_legacy_migration_preview
from server.routes import learning as learning_routes
from server.routes.shared_state import state

DEFAULT_PROFILE_ID = "shared-default"
FALLBACK_TIMESTAMP = "2026-03-10T00:00:00Z"


class DummyGetHandler:
    def __init__(self) -> None:
        self.wfile = io.BytesIO()
        self.status_code = None
        self.response_headers = []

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
def migration_workspace(tmp_path: Path) -> dict:
    project_root = tmp_path / "project"
    relay_dir = tmp_path / "relay"
    home_root = tmp_path / "home"
    project_root.mkdir(parents=True, exist_ok=True)
    relay_dir.mkdir(parents=True, exist_ok=True)
    home_root.mkdir(parents=True, exist_ok=True)
    _seed_legacy_sources(project_root)
    return {
        "project_root": project_root,
        "relay_dir": relay_dir,
        "home_root": home_root,
    }


def test_build_legacy_migration_preview_renders_expected_targets(migration_workspace: dict) -> None:
    preview = build_legacy_migration_preview(
        project_root=str(migration_workspace["project_root"]),
        relay_dir=str(migration_workspace["relay_dir"]),
        user_home=str(migration_workspace["home_root"]),
        profile_id=DEFAULT_PROFILE_ID,
        preview_timestamp=FALLBACK_TIMESTAMP,
    )

    sources = {source.source_name: source for source in preview.sources}
    assert sources["soul"].status == "ok"
    assert sources["soul"].location_type == "legacy_fallback"
    assert sources["memories"].status == "ok"
    assert sources["learning"].status == "ok"
    assert preview.warnings == ()

    targets = {target.target_name: target for target in preview.targets}
    assert set(targets) == {
        "PROJECT.md",
        "SOUL.md",
        "MEMORY.md",
        "LEARNING-INDEX.md",
        "LEARNING-frontend.md",
        "LEARNING-general.md",
        "LEARNING-python.md",
    }

    project_markdown = targets["PROJECT.md"].markdown_text
    assert "last_updated: '2026-03-08T12:00:00Z'" in project_markdown or "last_updated: 2026-03-08T12:00:00Z" in project_markdown
    assert "- Name: HyperRelay" in project_markdown
    assert "- Frameworks: Flask, Electron, SQLite" in project_markdown
    assert "- Project codename is Hyper Relay" in project_markdown

    soul_markdown = targets["SOUL.md"].markdown_text
    assert "migrated_from:" in soul_markdown
    assert "- Never remove explicit user rules" in soul_markdown
    assert "- communication: clinical" in soul_markdown

    memory_markdown = targets["MEMORY.md"].markdown_text
    assert "entries: 4" in memory_markdown
    assert "## Workflows" in memory_markdown
    assert "- Run targeted pytest only (2026-03-01)" in memory_markdown
    assert "- [disabled] Never silently enable prompt-bearing files (2026-03-03)" in memory_markdown

    learning_index_markdown = targets["LEARNING-INDEX.md"].markdown_text
    assert "total_files: 3" in learning_index_markdown
    assert "| LEARNING-python.md | python, windows | 1 |" in learning_index_markdown
    assert "| LEARNING-general.md |  | 1 |" in learning_index_markdown

    python_learning_markdown = targets["LEARNING-python.md"].markdown_text
    assert "# Python" in python_learning_markdown
    assert "- **Use py launcher** — On this machine use `py` instead of `python`." in python_learning_markdown

    frontend_learning_markdown = targets["LEARNING-frontend.md"].markdown_text
    assert "## Disabled Entries" in frontend_learning_markdown
    assert "- **Diff viewer seam** — Diff viewer rendering lives in `js/ui/diff-viewer.js`." in frontend_learning_markdown


def test_apply_legacy_migration_preview_preserves_legacy_routes(
    migration_workspace: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    preview = build_legacy_migration_preview(
        project_root=str(migration_workspace["project_root"]),
        relay_dir=str(migration_workspace["relay_dir"]),
        user_home=str(migration_workspace["home_root"]),
        profile_id=DEFAULT_PROFILE_ID,
        preview_timestamp=FALLBACK_TIMESTAMP,
    )
    result = apply_legacy_migration_preview(preview)

    assert {Path(path).name for path in result.backups_created} == {
        "soul.json.bak",
        "memories.json.bak",
        "learning.json.bak",
    }
    assert len(result.targets_written) == len(preview.targets)

    targets_by_name = {target.target_name: target for target in preview.targets}
    for target_name, preview_target in targets_by_name.items():
        target_path = Path(preview_target.absolute_path)
        assert target_path.exists()
        assert target_path.read_text(encoding="utf-8") == preview_target.markdown_text

    project_root = migration_workspace["project_root"]
    relay_dir = migration_workspace["relay_dir"]
    monkeypatch.setattr(state, "relay_dir", str(relay_dir), raising=False)
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(project_root), raising=False)
    monkeypatch.setattr(state, "get_project_id", lambda root: "phase4-preview-workspace", raising=False)

    soul_handler = DummyGetHandler()
    assert learning_routes.handle_get(soul_handler, "/api/soul", {}) is True
    soul_payload = soul_handler.json()
    assert soul_handler.status_code == 200
    assert soul_payload["ok"] is True
    assert soul_payload["soul"]["project"]["name"] == "HyperRelay"

    memories_handler = DummyGetHandler()
    assert learning_routes.handle_get(memories_handler, "/api/memories", {}) is True
    memories_payload = memories_handler.json()
    assert memories_handler.status_code == 200
    assert memories_payload["ok"] is True
    assert len(memories_payload["memories"]["items"]) == 4
    assert memories_payload["memories"]["items"][0]["text"] == "User prefers clinical, low-fluff answers"

    learning_handler = DummyGetHandler()
    assert learning_routes.handle_get(learning_handler, "/api/learning", {}) is True
    learning_payload = learning_handler.json()
    assert learning_handler.status_code == 200
    assert learning_payload["ok"] is True
    assert len(learning_payload["learning"]["items"]) == 3
    assert learning_payload["learning"]["items"][0]["title"] == "Use py launcher"


def test_build_legacy_migration_preview_handles_empty_and_malformed_sources(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    relay_dir = tmp_path / "relay"
    home_root = tmp_path / "home"
    project_root.mkdir(parents=True, exist_ok=True)
    relay_dir.mkdir(parents=True, exist_ok=True)
    home_root.mkdir(parents=True, exist_ok=True)

    memories_path = project_root / ".pinpals" / "memories.json"
    memories_path.parent.mkdir(parents=True, exist_ok=True)
    memories_path.write_text("", encoding="utf-8")

    learning_path = project_root / ".pinpals" / "learning.json"
    learning_path.parent.mkdir(parents=True, exist_ok=True)
    learning_path.write_text("{not-json", encoding="utf-8")

    preview = build_legacy_migration_preview(
        project_root=str(project_root),
        relay_dir=str(relay_dir),
        user_home=str(home_root),
        profile_id=DEFAULT_PROFILE_ID,
        preview_timestamp=FALLBACK_TIMESTAMP,
    )

    sources = {source.source_name: source for source in preview.sources}
    assert sources["soul"].status == "missing"
    assert sources["memories"].status == "empty"
    assert sources["learning"].status == "malformed"
    assert any("soul.json is missing" in warning for warning in preview.warnings)
    assert any("memories.json is empty" in warning for warning in preview.warnings)
    assert any("learning.json is malformed" in warning for warning in preview.warnings)

    targets = {target.target_name: target for target in preview.targets}
    assert FALLBACK_TIMESTAMP in targets["SOUL.md"].markdown_text
    assert FALLBACK_TIMESTAMP in targets["PROJECT.md"].markdown_text
    assert "No legacy learning entries were found." in targets["LEARNING-INDEX.md"].markdown_text
    assert "## Constraints" in targets["MEMORY.md"].markdown_text


def _seed_legacy_sources(project_root: Path) -> None:
    soul_payload = {
        "version": "1.0",
        "updated_at": "2026-03-08T12:00:00Z",
        "project": {
            "name": "HyperRelay",
            "type": "AI IDE",
            "primary_language": "Python 3.11",
            "frameworks": ["Flask", "Electron", "SQLite"],
        },
        "facts": [
            "Project codename is Hyper Relay",
            "Original app name was PinPals",
        ],
        "do_not_repeat": [
            "Never remove explicit user rules",
        ],
        "preferences": {
            "communication": "clinical",
            "review": "triple-check",
        },
    }
    memories_payload = {
        "version": 1,
        "updated_at": "2026-03-08T12:01:00Z",
        "items": [
            {
                "id": "mem_11111111",
                "category": "user_preference",
                "text": "User prefers clinical, low-fluff answers",
                "enabled": True,
                "created_at": "2026-03-01T00:00:00Z",
                "source": "ui",
            },
            {
                "id": "mem_22222222",
                "category": "workflow",
                "text": "Run targeted pytest only",
                "enabled": True,
                "created_at": "2026-03-01T01:00:00Z",
                "source": "tool",
            },
            {
                "id": "mem_33333333",
                "category": "project_fact",
                "text": "Legacy routes must remain live during rollout",
                "enabled": True,
                "created_at": "2026-03-02T00:00:00Z",
                "source": "tool",
            },
            {
                "id": "mem_44444444",
                "category": "constraint",
                "text": "Never silently enable prompt-bearing files",
                "enabled": False,
                "created_at": "2026-03-03T00:00:00Z",
                "source": "ui",
            },
        ],
    }
    learning_payload = {
        "version": 1,
        "updated_at": "2026-03-08T12:02:00Z",
        "items": [
            {
                "id": "learn_000001",
                "title": "Use py launcher",
                "text": "On this machine use `py` instead of `python`.",
                "tags": ["python", "windows"],
                "enabled": True,
            },
            {
                "id": "learn_000002",
                "title": "Diff viewer seam",
                "text": "Diff viewer rendering lives in `js/ui/diff-viewer.js`.",
                "tags": ["frontend", "diff-viewer"],
                "enabled": False,
            },
            {
                "id": "learn_000003",
                "title": "Fallback topic",
                "text": "Entries without tags should migrate into the general bucket.",
                "tags": [],
                "enabled": True,
            },
        ],
    }

    _write_json(project_root / ".hyperrelay" / "soul.json", soul_payload)
    _write_json(project_root / ".pinpals" / "memories.json", memories_payload)
    _write_json(project_root / ".pinpals" / "learning.json", learning_payload)


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
