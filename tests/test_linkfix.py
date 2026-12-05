"""linkfix -- a link in a reply shows its words and opens in a new tab (ide-14).

Plan: docs/PLANS/ide-product/2026-11-14-linkfix-links-show-and-open-in-a-new-tab.md

* L1-L2 (the renderer and both markdown paths): tests/test_linkfix_ui.js, run
  from here under node via _node() (same rule as tests/test_modelname.py: a
  missing node is a FAILURE, not a skip).
* L3 (every outside script or stylesheet in index.html names an exact x.y.z
  version): test_every_outside_script_is_pinned.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parent.parent
UI_TEST = REPO_ROOT / "tests" / "test_linkfix_ui.js"
INDEX_HTML = REPO_ROOT / "index.html"

OUTSIDE_HOST_RE = re.compile(r"^(?:https?:)?//", re.I)
EXACT_VERSION_RE = re.compile(r"(?:@|/)\d+\.\d+\.\d+(?=/|$)")


def _node():
    node = shutil.which("node")
    assert node, "node is not on PATH, so the page side of linkfix is never run. Not a skip."
    return node


def _run_ui_test(test_name: str | None = None, min_pass: int = 1) -> str:
    assert UI_TEST.exists(), UI_TEST
    cmd = [_node(), "--test"]
    if test_name:
        cmd.extend(["--test-name-pattern", f"^{re.escape(test_name)}$"])
    cmd.append(str(UI_TEST))
    done = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        cwd=str(REPO_ROOT),
        env=dict(os.environ),
    )
    out = done.stdout + done.stderr
    failing = re.findall(r"^not ok \d+ - (.*)$", out, flags=re.M)
    assert done.returncode == 0, "node --test failed: %s\n%s" % (failing, out[-4000:])
    passed = re.search(r"^# pass (\d+)$", out, flags=re.M)
    assert passed and int(passed.group(1)) >= min_pass, (
        "fewer page tests ran than were written:\n" + out[-2000:]
    )
    assert re.search(r"^# fail 0$", out, flags=re.M) and re.search(r"^# skipped 0$", out, flags=re.M)
    return out


def outside_urls_in_html(html: str) -> list[str]:
    """Return every <script src> and stylesheet <link href> URL on another host."""
    urls: list[str] = []
    for match in re.finditer(r"<script\b[^>]*\bsrc=[\"']([^\"']+)[\"'][^>]*>", html, flags=re.I):
        url = match.group(1).strip()
        if OUTSIDE_HOST_RE.match(url):
            urls.append(url)
    for tag_match in re.finditer(r"<link\b[^>]*>", html, flags=re.I):
        tag = tag_match.group(0)
        if not re.search(r"\brel=[\"']stylesheet[\"']", tag, flags=re.I):
            continue
        href_match = re.search(r"\bhref=[\"']([^\"']+)[\"']", tag, flags=re.I)
        if href_match:
            url = href_match.group(1).strip()
            if OUTSIDE_HOST_RE.match(url):
                urls.append(url)
    return urls


def unpinned_outside_urls(html: str) -> list[str]:
    """Return every outside script or stylesheet URL lacking an exact x.y.z version in its path."""
    unpinned: list[str] = []
    for url in outside_urls_in_html(html):
        path = urlsplit(url).path
        if not EXACT_VERSION_RE.search(path):
            unpinned.append(url)
    return unpinned


def test_the_page_side_passes_under_node():
    _run_ui_test(min_pass=9)


def test_words_not_undefined():
    _run_ui_test("test_words_not_undefined")


def test_old_and_new_token_forms():
    _run_ui_test("test_old_and_new_token_forms")


def test_link_without_href_is_text():
    _run_ui_test("test_link_without_href_is_text")


def test_empty_words_show_url():
    _run_ui_test("test_empty_words_show_url")


def test_huge_url_escaped():
    _run_ui_test("test_huge_url_escaped")


def test_unsafe_scheme_is_text():
    _run_ui_test("test_unsafe_scheme_is_text")


def test_code_span_link_untouched():
    _run_ui_test("test_code_span_link_untouched")


def test_link_renderer_registered_once():
    _run_ui_test("test_link_renderer_registered_once")


def test_autolink_new_tab():
    _run_ui_test("test_autolink_new_tab")


def test_every_outside_script_is_pinned():
    html = INDEX_HTML.read_text(encoding="utf-8")
    outside = outside_urls_in_html(html)
    assert len(outside) >= 10, outside
    assert unpinned_outside_urls(html) == [], (
        "every outside <script src> and stylesheet href in index.html must name an exact x.y.z version"
    )
    assert "https://cdn.jsdelivr.net/npm/marked@18.1.3/lib/marked.umd.js" in outside
    assert "https://cdn.tailwindcss.com/3.4.17" in outside
    assert "https://unpkg.com/wavesurfer.js@7.12.10/dist/wavesurfer.min.js" in outside

    # Inputs table: no outside scripts -> the test passes
    local_only = '<script src="js/app.js"></script><link rel="stylesheet" href="styles/main.css">'
    assert unpinned_outside_urls(local_only) == []

    # Inputs table & mutant guard: a major-only version like @7 or unpinned URL fails
    assert unpinned_outside_urls('<script src="https://unpkg.com/wavesurfer.js@7"></script>') == [
        "https://unpkg.com/wavesurfer.js@7"
    ]
    assert unpinned_outside_urls('<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>') == [
        "https://cdn.jsdelivr.net/npm/marked/marked.min.js"
    ]
    assert unpinned_outside_urls('<script src="https://cdn.tailwindcss.com"></script>') == [
        "https://cdn.tailwindcss.com"
    ]
    assert unpinned_outside_urls(
        '<link rel="stylesheet" href="https://cdn.example.com/lib@7/style.css">'
    ) == ["https://cdn.example.com/lib@7/style.css"]


def test_no_other_renderer_link_in_js():
    js_root = REPO_ROOT / "js"
    hits = []
    for path in sorted(js_root.rglob("*.js")):
        text = path.read_text(encoding="utf-8")
        if re.search(r"\brenderer\.link\b", text):
            hits.append(str(path.relative_to(REPO_ROOT)).replace("\\", "/"))
    assert hits == [], f"unexpected renderer.link in js/: {hits}"
    chat_render = (js_root / "ui" / "chat-render.js").read_text(encoding="utf-8")
    format_pipeline = (js_root / "components" / "format-pipeline.js").read_text(encoding="utf-8")
    assert "useLinkRenderer(marked)" in chat_render
    assert "useLinkRenderer(marked)" in format_pipeline
