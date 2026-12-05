"""Behavior tests for server/routes/presets.py (preset distribution).

Exercises the module's internals (_list_presets / _apply_preset) directly with
a fake HTTP handler + tmp active-project roots. Covers list shape, the two copy
targets (pinpals byte-equal; skills REPLACED-tree), and the three refusals
(no active root -> 409; target == HyperRelay's own root -> 409; unknown
preset -> 404).
"""
import io
import json
import os

import pytest

from server.routes import presets
from server.routes.shared_state import state


class FakeHandler:
    """Minimal stand-in for RelayHandler that captures the JSON response."""

    def __init__(self, body=None):
        raw = json.dumps(body if body is not None else {}).encode("utf-8")
        self.rfile = io.BytesIO(raw)
        self.headers = {"Content-Length": str(len(raw))}
        self.wfile = io.BytesIO()
        self.status = 200
        self.sent_headers = {}

    def send_response(self, status):
        self.status = status

    def send_header(self, key, value):
        self.sent_headers[key] = value

    def end_headers(self):
        pass

    @property
    def json(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _set_active_root(monkeypatch, value):
    monkeypatch.setattr(state, "get_active_project_root", lambda: value)


# ── 1. list ──────────────────────────────────────────────────────────

def test_list_presets_returns_default_entry():
    handler = FakeHandler()
    assert presets._list_presets(handler) is True
    entries = handler.json["presets"]
    default = next((p for p in entries if p["name"] == "default"), None)
    assert default is not None, "default preset missing from list"
    assert default["nickname"] == "Default"
    assert default["file"] == "pinpals.md"


# ── 2. apply pinpals (byte-equal copy) ───────────────────────────────

def test_apply_pinpals_copies_byte_equal(tmp_path, monkeypatch):
    _set_active_root(monkeypatch, str(tmp_path))
    handler = FakeHandler({"preset": "default", "target": "pinpals"})
    assert presets._apply_preset(handler) is True
    assert handler.status == 200
    dst = tmp_path / "pinpals.md"
    assert dst.exists(), "pinpals.md was not copied to the active root"
    src = os.path.join(presets._PRESETS_DIR, "default", "pinpals.md")
    with open(src, "rb") as fh:
        src_bytes = fh.read()
    assert dst.read_bytes() == src_bytes, "copied pinpals.md is not byte-equal to source"


# ── 3. apply skills (REPLACED tree, not merged) ──────────────────────

def test_apply_skills_replaces_tree(tmp_path, monkeypatch):
    _set_active_root(monkeypatch, str(tmp_path))
    # Seed a stale destination with an extra file that must NOT survive.
    stale_dir = tmp_path / "BUNDLED-SKILLS"
    stale_dir.mkdir()
    stale_file = stale_dir / "STALE-must-vanish.md"
    stale_file.write_text("stale", encoding="utf-8")

    handler = FakeHandler({"preset": "default", "target": "skills"})
    assert presets._apply_preset(handler) is True
    assert handler.status == 200

    dst = tmp_path / "BUNDLED-SKILLS"
    assert dst.is_dir()
    assert not stale_file.exists(), "REPLACED-tree violated: stale file survived (merge, not replace)"

    expected = sum(len(files) for _, _, files in os.walk(presets._SKILLS_DIR))
    actual = sum(len(files) for _, _, files in os.walk(dst))
    assert actual == expected, f"file count mismatch: dst={actual} src={expected}"
    assert handler.json["files"] == expected


# ── 4. refusal: no active project root -> 409 ────────────────────────

def test_apply_no_active_root_refused(tmp_path, monkeypatch):
    _set_active_root(monkeypatch, "")
    handler = FakeHandler({"preset": "default", "target": "pinpals"})
    assert presets._apply_preset(handler) is True
    assert handler.status == 409
    assert "error" in handler.json
    # Nothing copied anywhere under tmp.
    assert not any(tmp_path.iterdir()), "files were written despite no active root"


# ── 5. refusal: active root == HyperRelay's own root -> 409 ───────────

def test_apply_onto_self_refused(monkeypatch):
    _set_active_root(monkeypatch, presets._REPO_ROOT)
    handler = FakeHandler({"preset": "default", "target": "pinpals"})
    assert presets._apply_preset(handler) is True
    assert handler.status == 409
    assert "HyperRelay" in handler.json["error"]


# ── 6. unknown preset -> 404 ─────────────────────────────────────────

def test_apply_unknown_preset_404(tmp_path, monkeypatch):
    _set_active_root(monkeypatch, str(tmp_path))
    handler = FakeHandler({"preset": "does-not-exist", "target": "pinpals"})
    assert presets._apply_preset(handler) is True
    assert handler.status == 404
    assert "does-not-exist" in handler.json["error"]


# -- 7. the skills count is SKILL folders; the whole folder still ships --------

def test_apply_skills_counts_skill_folders_only(tmp_path, monkeypatch):
    src = tmp_path / "src"
    for name in ("alpha", "beta"):
        (src / name).mkdir(parents=True)
        (src / name / "SKILL.md").write_text("x", encoding="utf-8")
    (src / "alpha" / "references").mkdir()
    (src / "alpha" / "references" / "method.md").write_text("m", encoding="utf-8")
    (src / ".claude-plugin").mkdir()
    (src / ".claude-plugin" / "SKILL.md").write_text("a dot-folder is never a skill")
    (src / "README.md").write_text("a loose file is never a skill", encoding="utf-8")
    (src / "notes").mkdir()
    (src / "notes" / "x.md").write_text("a folder without SKILL.md", encoding="utf-8")
    monkeypatch.setattr(presets, "_SKILLS_DIR", str(src))
    project = tmp_path / "project"
    project.mkdir()
    _set_active_root(monkeypatch, str(project))
    handler = FakeHandler({"preset": "default", "target": "skills"})
    assert presets._apply_preset(handler) is True
    assert handler.status == 200
    assert handler.json["skills"] == 2
    assert handler.json["files"] == 6
    assert (project / "BUNDLED-SKILLS" / ".claude-plugin" / "SKILL.md").is_file()
    assert (project / "BUNDLED-SKILLS" / "alpha" / "references" / "method.md").is_file()


def test_apply_skills_ships_the_live_folders_and_counts_as_the_lint_does(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, os.path.join(presets._REPO_ROOT, "tools"))
    import skill_lint

    _set_active_root(monkeypatch, str(tmp_path))
    handler = FakeHandler({"preset": "default", "target": "skills"})
    assert presets._apply_preset(handler) is True
    assert handler.status == 200
    dst = tmp_path / "BUNDLED-SKILLS"
    assert (dst / "universal-tdd" / "SKILL.md").is_file()
    assert handler.json["skills"] == skill_lint.lint_root(dst).skills > 0
