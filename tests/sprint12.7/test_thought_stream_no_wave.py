"""Regression tripwire: the streaming wave must NEVER render inside thought bubbles.

Bug (2026-06-04, LA-reported during S2.5-b Slice 1a grok-4 live-verify): a SECOND
streaming-wave indicator ("Frolicking...") appeared INSIDE the live thought bubble,
in addition to the correct one in the main chat stream ("Storyboarding..."). Root
cause: thought-stream.js creates a per-thought StreamingMarkdownRenderer (for live
markdown of the reasoning text), and StreamingMarkdownRenderer.create()
UNCONDITIONALLY mounted a streaming wave into its container. The wave is the
main-chat-stream "AI is working" indicator -- it must never appear in thought bubbles.

Fix: create() honors a { suppressWave: true } option; the thought renderer passes it
(keeping markdown rendering, dropping the wave decoration).

Static-text tripwire (Tier B per universal-test-discipline section 8; matches the
test_c5_streaming_wave.py convention -- no JS execution. Behavioral parity is verified
by the LA live-verify, as with every Sprint 12.7 UI surface per ADR-025).
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RENDERER = ROOT / "js" / "ui" / "streaming-renderer.js"
THOUGHT = ROOT / "js" / "features" / "streaming" / "handlers" / "thought-stream.js"


def test_create_accepts_options_argument():
    src = RENDERER.read_text(encoding="utf-8")
    assert re.search(r"function create\(\s*containerEl\s*,\s*\w+", src), (
        "StreamingMarkdownRenderer.create() must accept an options argument so "
        "callers can opt out of the wave"
    )


def test_wave_build_is_gated_on_suppress_wave():
    src = RENDERER.read_text(encoding="utf-8")
    assert "suppressWave" in src, (
        "streaming-renderer.create() must honor a suppressWave option"
    )
    # The StreamingWave.build() call must be guarded by a negated suppress check,
    # so suppressWave:true skips mounting the wave entirely.
    assert re.search(
        r"!\s*_?suppressWave\)?\s*\)\s*\{[\s\S]{0,160}StreamingWave\.build", src,
    ) or re.search(
        r"!\s*_?suppressWave[\s\S]{0,160}StreamingWave\.build", src,
    ), (
        "the StreamingWave.build() call must be gated by !suppressWave so the wave "
        "is not mounted when suppression is requested"
    )


def test_thought_renderer_passes_suppress_wave():
    src = THOUGHT.read_text(encoding="utf-8")
    assert re.search(
        r"StreamingMarkdownRenderer\.create\([^)]*suppressWave", src,
    ), (
        "thought-stream.js must pass { suppressWave: true } to "
        "StreamingMarkdownRenderer.create() -- the streaming wave must render ONLY "
        "in the main chat stream, never inside a thought bubble"
    )
