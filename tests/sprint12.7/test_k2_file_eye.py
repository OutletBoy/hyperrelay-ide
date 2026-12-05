"""Sprint 12.7 K2 -- File-eye chip tripwire."""
import re
from pathlib import Path

HTML_PATH = Path(__file__).resolve().parents[2] / "index.html"
CHAT_PANE = Path(__file__).resolve().parents[2] / "js" / "components" / "chat-pane.js"


def test_chip_eye_class_in_html():
    html = HTML_PATH.read_text(encoding="utf-8")
    assert re.search(r'id="toggle-file"\s+class="[^"]*\bchip\s+chip-eye\b', html)


def test_eye_open_default():
    html = HTML_PATH.read_text(encoding="utf-8")
    pattern = r'id="toggle-file"[^>]*aria-pressed="true"'
    assert re.search(pattern, html), (
        "File chip must default aria-pressed='true' (include active file)"
    )


def test_eye_open_icon():
    html = HTML_PATH.read_text(encoding="utf-8")
    pattern = r'id="toggle-file"[\s\S]*?<i\s+class="[^"]*\bfa-regular\s+fa-eye\b'
    assert re.search(pattern, html), (
        "File chip default state must show fa-regular fa-eye"
    )


def test_chat_pane_eye_state_handler():
    src = CHAT_PANE.read_text(encoding="utf-8")
    assert "fa-eye-slash" in src, (
        "chat-pane.js must swap to fa-eye-slash when chip is toggled off"
    )
    assert "fa-eye" in src
    assert "aria-pressed" in src or "ariaPressed" in src
