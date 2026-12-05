"""Sprint 12.7 K1 -- 4-row composer tripwire."""
import re
from pathlib import Path

HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"
CSS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "composer.css"
CHIP_CSS_PATH = Path(__file__).resolve().parents[2] / "js" / "components" / "chip.css"


def test_files_exist():
    assert CSS_PATH.exists() and CHIP_CSS_PATH.exists()


def test_index_imports():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r'<link\s+rel="stylesheet"\s+href="js/components/composer\.css"', html)
    assert re.search(r'<link\s+rel="stylesheet"\s+href="js/components/chip\.css"', html)


def test_composer_root_class():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r'<div\s+class="[^"]*\bcomposer\b', html)


def test_four_rows_present():
    html = HTML_PATH.read_text(encoding="utf-8")
    for cls in ('composer-controls', 'composer-chips', 'composer-input', 'composer-hint'):
        assert re.search(rf'class="[^"]*\b{cls}\b', html), f"Missing .{cls} row in composer"


def test_chip_primitive_geometry():
    css = CHIP_CSS_PATH.read_text(encoding="utf-8")
    pattern = (
        r"\.chip\s*\{[^}]*"
        r"display:\s*inline-flex"
        r"[^}]*padding:\s*4px\s+10px"
        r"[^}]*border-radius:\s*4px"
    )
    assert re.search(pattern, css, re.DOTALL)
