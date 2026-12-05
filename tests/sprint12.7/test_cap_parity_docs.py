"""cap-parity documentation tripwires (Smart-Sync trigger (a) + (b))."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_guide_documents_vertex_normalization():
    md = (REPO / "docs/Master-Project-Guide/rebuild/backend/agent-capabilities.md").read_text(encoding="utf-8")
    assert "Vertex" in md and ("publishers/google/models" in md or "bare" in md.lower())
    assert "thinking_levels" in md


def test_tutorial_documents_level_vs_budget():
    md = (REPO / "skills/hyperrelay-tutorial/SKILL-rebuild.md").read_text(encoding="utf-8")
    assert "thinking level" in md.lower() or "thinkinglevel" in md.lower()
