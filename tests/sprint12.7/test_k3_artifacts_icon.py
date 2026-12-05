"""Sprint 12.7 K3 -- Artifacts icon-only chip tripwire."""
import re
from pathlib import Path

HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"


def test_artifacts_icon_only():
    html = HTML_PATH.read_text(encoding="utf-8")
    pattern = r'id="toggle-artifacts"[^>]*class="[^"]*\bchip\s+chip-icon-only\b'
    assert re.search(pattern, html)


def test_artifacts_aria_label_preserved():
    html = HTML_PATH.read_text(encoding="utf-8")
    pattern = r'id="toggle-artifacts"[^>]*aria-label="Artifacts panel"'
    assert re.search(pattern, html), (
        "Artifacts chip MUST preserve aria-label for screen readers + downstream LLM"
    )


def test_artifacts_title_preserved():
    html = HTML_PATH.read_text(encoding="utf-8")
    pattern = r'id="toggle-artifacts"[^>]*title="Artifacts panel'
    assert re.search(pattern, html), (
        "Artifacts chip MUST preserve title attribute for hover tooltip"
    )


def test_artifacts_no_text_label():
    html = HTML_PATH.read_text(encoding="utf-8")
    # Find the chip's outer markup and verify no <span>Artifacts</span> inside
    pattern = r'id="toggle-artifacts"[\s\S]*?</button>'
    m = re.search(pattern, html)
    assert m, "Artifacts chip not found"
    inner = m.group(0)
    assert '<span>Artifacts</span>' not in inner, (
        "Artifacts chip must drop the visible 'Artifacts' text label (icon-only)"
    )
