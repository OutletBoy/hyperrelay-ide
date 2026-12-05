"""backslashpath -- a folder path ending in a backslash keeps its code box closed.

Plan: docs/PLANS/ide-product/2026-11-19-backslashpath-a-path-ending-in-a-backslash-keeps-its-code-box.md

Drives the real js/components/format-pipeline.js (finished/reloaded replies),
js/renderer.js (SequentialRenderer for structured provider replies), and
js/ui/streaming-renderer.js (live streaming replies) under node via _node()
(missing node is a FAILURE, never a skip -- same rule as tests/test_linkfix.py).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

LA_FIXTURE = (
    "Here is `E:\\switch\\breeze\\`.\n\n"
    "First paragraph after the path.\n\n"
    "Second paragraph after the path."
)

# Node harness that loads the real browser renderers with a CommonMark-accurate
# marked stub (CommonMark 2.4 backslash escapes + 6.1 code spans + 6.6 raw HTML
# inline tags, matching marked@18.1.3 loaded by index.html).
NODE_HARNESS = r"""
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');
const { pathToFileURL } = require('url');

const ROOT = process.cwd();
const modUrl = (...p) => pathToFileURL(path.join(ROOT, ...p)).href;

// Minimal DOM globals needed by streaming-renderer.js, format-pipeline.js, renderer.js
global.window = global;
global.requestAnimationFrame = () => 1;
global.cancelAnimationFrame = () => {};
global.setTimeout = () => 0;
global.addEventListener = () => {};
global.CustomEvent = class CustomEvent {
    constructor(type, init) {
        this.type = type;
        this.detail = init && init.detail;
    }
};

function makeFakeEl(tag) {
    return {
        tagName: String(tag || 'DIV').toUpperCase(),
        id: '',
        className: '',
        textContent: '',
        innerHTML: '',
        dataset: {},
        style: {},
        children: [],
        parentNode: null,
        setAttribute() {},
        getAttribute() { return null; },
        removeAttribute() {},
        appendChild(child) {
            if (child) {
                child.parentNode = this;
                this.children.push(child);
            }
            return child;
        },
        removeChild(child) {
            const idx = this.children.indexOf(child);
            if (idx >= 0) this.children.splice(idx, 1);
            if (child) child.parentNode = null;
            return child;
        },
        closest() { return null; },
        querySelector() { return null; },
        querySelectorAll() { return []; },
        addEventListener() {},
        classList: { contains() { return false; }, add() {}, remove() {} }
    };
}

global.document = {
    head: makeFakeEl('head'),
    fonts: { ready: Promise.resolve() },
    createElement(tag) { return makeFakeEl(tag); },
    getElementById() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    addEventListener() {},
    dispatchEvent() { return true; }
};
global.window.generateWidgetId = (kind, msgId, key) => `${kind}:${msgId}:${key}`;
global.window.getWidgetState = () => null;
global.window.createToolWidget = () => '';

function escHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

// CommonMark ASCII punctuation escapable by backslash outside code spans (CM 2.4).
const ASCII_PUNCT = new Set('!"#$%&\'()*+,-./:;<=>?@[\\]^_`{|}~');

/**
 * CommonMark-accurate inline parser modeling marked@18.1.3:
 *   1. Backslash escapes (\<, \\, \`, \_, ...) outside code spans consume `\`
 *      and emit HTML-escaped punctuation (this is why raw HTML `<code>...\</code>`
 *      fed to marked.parse() gets its closing `</code>` mangled into `&lt;/code&gt;`).
 *   2. Inline code spans (`...`, ``...``) keep backslashes literal.
 *   3. Raw inline HTML tags (<code>, </code>, <br>, <pre ...>, </pre>, <a ...>, </a>)
 *      pass through without opening a verbatim scope (CommonMark 6.6).
 */
function parseCommonMarkInline(src) {
    const len = src.length;
    let i = 0;
    let out = '';

    while (i < len) {
        const ch = src.charAt(i);

        // 1. Backslash escape (CommonMark 2.4): \ + ASCII punctuation
        if (ch === '\\' && i + 1 < len && ASCII_PUNCT.has(src.charAt(i + 1))) {
            out += escHtml(src.charAt(i + 1));
            i += 2;
            continue;
        }

        // 2. Code span (CommonMark 6.1): matching run of N backticks, backslashes literal
        if (ch === '`') {
            let openEnd = i;
            while (openEnd < len && src.charAt(openEnd) === '`') openEnd++;
            const runLen = openEnd - i;
            let j = openEnd;
            let closeStart = -1;
            while (j < len) {
                if (src.charAt(j) === '`') {
                    const cStart = j;
                    while (j < len && src.charAt(j) === '`') j++;
                    if (j - cStart === runLen) {
                        closeStart = cStart;
                        break;
                    }
                } else {
                    j++;
                }
            }
            if (closeStart !== -1) {
                let code = src.slice(openEnd, closeStart);
                if (code.length >= 2 && code[0] === ' ' && code[code.length - 1] === ' ' && /[^ ]/.test(code)) {
                    code = code.slice(1, -1);
                }
                out += `<code>${escHtml(code)}</code>`;
                i = closeStart + runLen;
                continue;
            }
            out += src.slice(i, openEnd);
            i = openEnd;
            continue;
        }

        // 3. Raw inline HTML tag (CommonMark 6.6): emitted verbatim, does NOT shield inner text
        if (ch === '<') {
            const tagMatch = src.slice(i).match(/^<\/?[A-Za-z][A-Za-z0-9-]*(?:\s+[^<>]*)?\/?>/);
            if (tagMatch) {
                out += tagMatch[0];
                i += tagMatch[0].length;
                continue;
            }
        }

        out += ch;
        i++;
    }
    return out;
}

function makeCommonMarkMarked() {
    class Renderer {}
    return {
        Renderer,
        setOptions() {},
        use() {},
        parse(src) {
            const text = String(src || '');
            // Block-level <pre> at start of input/paragraph is HTML block type 1 (CommonMark 4.6).
            // Otherwise inline parsing runs across the paragraph (including raw inline HTML tags).
            const blocks = text.split(/\n{2,}/);
            return blocks.map((blk) => {
                const trimmed = blk.trim();
                if (!trimmed) return '';
                if (/^<pre\b[^>]*>[\s\S]*<\/pre>$/.test(trimmed)) {
                    return trimmed;
                }
                return `<p>${parseCommonMarkInline(blk)}</p>`;
            }).join('\n');
        }
    };
}

global.marked = makeCommonMarkMarked();

const req = JSON.parse(fs.readFileSync(0, 'utf8'));

// Classic scripts in index.html order: js/ui/code-spans.js, then js/ui/streaming-renderer.js.
// req.withoutCodeSpans models a page where the shared module failed to load.
function loadClassic(...p) {
    vm.runInThisContext(fs.readFileSync(path.join(ROOT, ...p), 'utf8'), { filename: p.join('/') });
}
if (!req.withoutCodeSpans) loadClassic('js', 'ui', 'code-spans.js');
loadClassic('js', 'ui', 'streaming-renderer.js');

async function main() {

    const fp = await import(modUrl('js', 'components', 'format-pipeline.js'));
    const srMod = await import(modUrl('js', 'renderer.js'));
    const SequentialRenderer = srMod.default || global.SequentialRenderer;

    function renderStreamingChunks(chunks) {
        const container = makeFakeEl('div');
        const renderer = global.window.StreamingMarkdownRenderer.create(container, { suppressWave: true });
        const snapshots = [];
        for (const chunk of chunks) {
            renderer.appendDelta(chunk);
            snapshots.push(
                global.window.StreamingMarkdownRenderer._parseStreamingMarkdown(renderer.getFullText()).html
            );
        }
        renderer.finalize();
        const html = container.children
            .filter((el) => el.className === 'sr-segment')
            .map((el) => el.innerHTML)
            .join('');
        return { html, snapshots };
    }

    const result = {};

    if (req.mode === 'both') {
        global.marked = makeCommonMarkMarked();
        result.finished = fp.formatAIResponseSafe(req.text, 'msg-test');
        result.formatMessageWithCode = fp.formatMessageWithCode(req.text);
        const streamed = renderStreamingChunks(req.chunks || [req.text]);
        result.streaming = streamed.html;
        result.snapshots = streamed.snapshots;
    } else if (req.mode === 'reload') {
        global.marked = makeCommonMarkMarked();
        const firstFinished = fp.formatAIResponseSafe(req.text, 'msg-reload');
        global.marked = makeCommonMarkMarked();
        const secondFinished = fp.formatAIResponseSafe(req.text, 'msg-reload');
        const firstStream = renderStreamingChunks([req.text]).html;
        const secondStream = renderStreamingChunks([req.text]).html;
        result.firstFinished = firstFinished;
        result.secondFinished = secondFinished;
        result.firstStream = firstStream;
        result.secondStream = secondStream;
    } else if (req.mode === 'providers') {
        const fixture = req.text;
        global.marked = makeCommonMarkMarked();
        const claude = SequentialRenderer.render([{ type: 'text', text: fixture }], 'msg-claude');
        global.marked = makeCommonMarkMarked();
        const gemini = SequentialRenderer.render([{ type: 'text', text: fixture }], 'msg-gemini');
        global.marked = makeCommonMarkMarked();
        const openai = SequentialRenderer.render([{ role: 'assistant', content: fixture }], 'msg-openai');
        global.marked = makeCommonMarkMarked();
        const plain = fp.formatAIResponseSafe(fixture, 'msg-plain');
        const streamed = renderStreamingChunks([fixture]).html;
        result.claude = claude;
        result.gemini = gemini;
        result.openai = openai;
        result.plain = plain;
        result.streaming = streamed;
    }

    process.stdout.write(JSON.stringify(result));
}

main().catch((err) => {
    process.stderr.write(String(err && err.stack || err) + '\n');
    process.exit(1);
});
"""


def _node() -> str:
    node = shutil.which("node")
    assert node, "node is not on PATH, so the page side of backslashpath is never run. Not a skip."
    return node


def _run_node(payload: dict) -> dict:
    done = subprocess.run(
        [_node(), "-e", NODE_HARNESS],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        cwd=str(REPO_ROOT),
        env=dict(os.environ),
    )
    assert done.returncode == 0, f"node harness failed (rc={done.returncode}):\n{done.stderr}\n{done.stdout}"
    return json.loads(done.stdout)


class _CodeHtmlInspector(HTMLParser):
    """Parse rendered HTML and inspect <code> / <pre> balance and text placement."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.code_depth = 0
        self.pre_depth = 0
        self.max_code_depth = 0
        self.code_open_count = 0
        self.code_close_count = 0
        self.pre_open_count = 0
        self.pre_close_count = 0
        self.inline_codes: list[str] = []
        self.fenced_codes: list[str] = []
        self.outside_parts: list[str] = []
        self.em_inside_code = 0
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "pre":
            self.pre_depth += 1
            self.pre_open_count += 1
        elif t == "code":
            self.code_open_count += 1
            if self.code_depth == 0:
                self._buf = []
            self.code_depth += 1
            if self.code_depth > self.max_code_depth:
                self.max_code_depth = self.code_depth
        elif t in ("em", "strong") and self.code_depth > 0:
            self.em_inside_code += 1
        elif t == "br" and self.code_depth == 0:
            self.outside_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "pre":
            self.pre_close_count += 1
            if self.pre_depth > 0:
                self.pre_depth -= 1
        elif t == "code":
            self.code_close_count += 1
            if self.code_depth > 0:
                self.code_depth -= 1
                if self.code_depth == 0:
                    text = "".join(self._buf)
                    if self.pre_depth > 0:
                        self.fenced_codes.append(text)
                    else:
                        self.inline_codes.append(text)
                    self._buf = []

    def handle_data(self, data: str) -> None:
        if self.code_depth > 0:
            self._buf.append(data)
        else:
            self.outside_parts.append(data)

    @property
    def unclosed_code(self) -> int:
        return self.code_depth

    @property
    def unclosed_pre(self) -> int:
        return self.pre_depth

    @property
    def outside_text(self) -> str:
        return "".join(self.outside_parts)


def _inspect(html: str) -> _CodeHtmlInspector:
    parser = _CodeHtmlInspector()
    parser.feed(html)
    parser.close()
    return parser


def _assert_trailing_backslash_ok(html: str, label: str) -> None:
    info = _inspect(html)
    assert info.unclosed_code == 0, f"{label}: unclosed <code> tag(s) in {html!r}"
    assert info.code_open_count == 1 and info.code_close_count == 1, (
        f"{label}: expected 1 closed <code>, got open={info.code_open_count} close={info.code_close_count} in {html!r}"
    )
    assert info.inline_codes == ["E:\\switch\\breeze\\"], (
        f"{label}: expected inline code ['E:\\\\switch\\\\breeze\\\\'], got {info.inline_codes!r} in {html!r}"
    )
    assert "</code>" not in info.inline_codes[0], f"{label}: leaked closing tag into code text: {html!r}"
    assert "First paragraph after the path." in info.outside_text, (
        f"{label}: first paragraph swallowed into code box: {html!r}"
    )
    assert "Second paragraph after the path." in info.outside_text, (
        f"{label}: second paragraph swallowed into code box: {html!r}"
    )


def test_a_trailing_backslash_path_keeps_its_box_closed():
    """Done-test (P1/P2/P3): `E:\\switch\\breeze\\` + two paragraphs renders as one code box and two plain paragraphs."""
    res = _run_node({"mode": "both", "text": LA_FIXTURE})
    _assert_trailing_backslash_ok(res["finished"], "finished (formatAIResponseSafe)")
    _assert_trailing_backslash_ok(res["streaming"], "streaming (StreamingMarkdownRenderer)")


def test_an_unclosed_backtick_does_not_swallow_the_reply():
    """Inputs table (missing): no closing backtick stays plain text, never a box swallowing the reply."""
    text = (
        "An unclosed `E:\\switch\\breeze\\ path stays plain.\n\n"
        "First paragraph after.\n\n"
        "Second paragraph after."
    )
    res = _run_node({"mode": "both", "text": text})
    for label in ("finished", "streaming"):
        info = _inspect(res[label])
        assert info.unclosed_code == 0, f"{label}: unclosed <code> in {res[label]!r}"
        assert info.code_open_count == 0, f"{label}: unclosed backtick opened a code box in {res[label]!r}"
        assert "First paragraph after." in info.outside_text
        assert "Second paragraph after." in info.outside_text


def test_an_escaped_backtick_outside_code_stays_literal():
    """Inputs table (torn or corrupt): stray \\` outside code stays a literal backtick and does not open a box."""
    text = "A literal \\` stays literal and `E:\\switch\\breeze\\` is code."
    res = _run_node({"mode": "both", "text": text})
    for label in ("finished", "streaming"):
        info = _inspect(res[label])
        assert info.unclosed_code == 0, f"{label}: unclosed <code> in {res[label]!r}"
        assert info.inline_codes == ["E:\\switch\\breeze\\"], (
            f"{label}: stray \\` corrupted code span: got {info.inline_codes!r} in {res[label]!r}"
        )
        assert "A literal ` stays literal" in info.outside_text, (
            f"{label}: escaped backtick did not render as literal backtick: {info.outside_text!r}"
        )


def test_a_huge_path_is_one_box():
    """Inputs table (empty or huge): empty `` stays unchanged; a 10,000-char path ending in \\ is one code box."""
    empty_text = "Empty `` span and `ok` here."
    res_empty = _run_node({"mode": "both", "text": empty_text})
    for label in ("finished", "streaming"):
        info = _inspect(res_empty[label])
        assert info.unclosed_code == 0
        assert info.inline_codes == ["ok"], (
            f"{label}: empty `` swallowed following text: got {info.inline_codes!r} in {res_empty[label]!r}"
        )
        assert "Empty `` span" in info.outside_text, (
            f"{label}: empty `` was not kept unchanged: {info.outside_text!r}"
        )

    huge_path = "E:\\" + ("dir\\" * 2500)
    assert len(huge_path) > 10000 and huge_path.endswith("\\")
    huge_text = f"Huge `{huge_path}` path.\n\nAfter huge path."
    res_huge = _run_node({"mode": "both", "text": huge_text})
    for label in ("finished", "streaming"):
        info = _inspect(res_huge[label])
        assert info.unclosed_code == 0, f"{label}: unclosed <code> on huge path"
        assert info.inline_codes == [huge_path], f"{label}: huge path did not stay one intact box"
        assert "After huge path." in info.outside_text


def test_unc_and_drive_root_paths_close():
    """Inputs table (out of range): UNC `\\\\server\\share\\` and drive root `C:\\` alone both close cleanly."""
    text = "UNC `\\\\server\\share\\` and drive `C:\\` alone.\n\nPlain text after."
    res = _run_node({"mode": "both", "text": text})
    for label in ("finished", "streaming"):
        info = _inspect(res[label])
        assert info.unclosed_code == 0, f"{label}: unclosed <code> in {res[label]!r}"
        assert info.inline_codes == ["\\\\server\\share\\", "C:\\"], (
            f"{label}: expected UNC and drive root intact, got {info.inline_codes!r} in {res[label]!r}"
        )
        assert "Plain text after." in info.outside_text


def test_a_reload_renders_the_same():
    """Inputs table (stale or replayed): re-rendering the same reply on reload produces identical HTML."""
    res = _run_node({"mode": "reload", "text": LA_FIXTURE})
    assert res["firstFinished"] == res["secondFinished"]
    assert res["firstStream"] == res["secondStream"]
    _assert_trailing_backslash_ok(res["firstFinished"], "reload finished")
    _assert_trailing_backslash_ok(res["firstStream"], "reload streaming")


def test_a_chunk_ending_in_a_backslash_still_closes():
    """Inputs table (failure part-way) + P3: a stream cut right after `\\` closes when `` ` `` arrives."""
    chunks = [
        "Here is `E:\\switch\\breeze\\",
        "`.\n\nFirst paragraph after the path.\n\n",
        "Second paragraph after the path.",
    ]
    res = _run_node({"mode": "both", "text": LA_FIXTURE, "chunks": chunks})

    # Mid-stream after chunk 1 (ends right on the trailing backslash): no unclosed <code> tag.
    mid = _inspect(res["snapshots"][0])
    assert mid.unclosed_code == 0 and mid.code_open_count == 0, (
        f"chunk ending on backslash opened an unclosed code box: {res['snapshots'][0]!r}"
    )

    # After closing backtick and remaining paragraphs arrive: agrees with finished view.
    _assert_trailing_backslash_ok(res["streaming"], "chunked streaming")
    _assert_trailing_backslash_ok(res["finished"], "finished")

    # Underscores inside a backslash path must not turn into <em> inside <code> while streaming.
    under_text = "Path `E:\\my_folder\\sub_dir\\` and _italic_."
    res_under = _run_node({"mode": "both", "text": under_text, "chunks": ["Path `E:\\my_folder\\sub_dir\\", "` and _italic_."]})
    for label in ("finished", "streaming"):
        info = _inspect(res_under[label])
        assert info.unclosed_code == 0
        assert info.em_inside_code == 0, f"{label}: injected <em>/<strong> inside <code>: {res_under[label]!r}"
        assert info.inline_codes == ["E:\\my_folder\\sub_dir\\"]


def test_a_fence_line_ending_in_a_backslash_closes():
    """Edge-case hunt: a fenced block whose last line ends in a backslash closes cleanly."""
    with_prose = (
        "Here is the path:\n"
        "```text\n"
        "E:\\switch\\breeze\\\n"
        "```\n\n"
        "Paragraph after fence."
    )
    res_prose = _run_node({"mode": "both", "text": with_prose})
    for label in ("finished", "streaming"):
        info = _inspect(res_prose[label])
        assert info.unclosed_pre == 0 and info.unclosed_code == 0, (
            f"{label}: unclosed fence in {res_prose[label]!r}"
        )
        assert info.fenced_codes == ["E:\\switch\\breeze\\"], (
            f"{label}: expected fenced code ['E:\\\\switch\\\\breeze\\\\'], got {info.fenced_codes!r} in {res_prose[label]!r}"
        )
        assert "Paragraph after fence." in info.outside_text, (
            f"{label}: prose after fence swallowed into code block: {res_prose[label]!r}"
        )

    eof_fence = "```text\nE:\\switch\\breeze\\\n```"
    res_eof = _run_node({"mode": "both", "text": eof_fence})
    for label in ("finished", "streaming"):
        info = _inspect(res_eof[label])
        assert info.unclosed_pre == 0 and info.unclosed_code == 0, (
            f"{label}: EOF fence without trailing newline failed to close: {res_eof[label]!r}"
        )
        assert info.fenced_codes == ["E:\\switch\\breeze\\"], (
            f"{label}: EOF fence swallowed closing backticks: {info.fenced_codes!r} in {res_eof[label]!r}"
        )


def test_double_backtick_span_with_a_backslash():
    """Edge-case hunt: double backticks around a path with a backtick and trailing backslash."""
    text = "Double ``E:\\a\\`b\\`` and after.\n\nNext paragraph."
    res = _run_node({"mode": "both", "text": text})
    for label in ("finished", "streaming"):
        info = _inspect(res[label])
        assert info.unclosed_code == 0, f"{label}: unclosed <code> in {res[label]!r}"
        assert info.inline_codes == ["E:\\a\\`b\\"], (
            f"{label}: double-backtick span broken: got {info.inline_codes!r} in {res[label]!r}"
        )
        assert "and after." in info.outside_text
        assert "Next paragraph." in info.outside_text


def test_every_provider_reply_renders_the_same():
    """Edge-case hunt: Claude, Gemini, and OpenAI-shaped replies render identically."""
    res = _run_node({"mode": "providers", "text": LA_FIXTURE})
    for provider in ("claude", "gemini", "openai", "plain", "streaming"):
        _assert_trailing_backslash_ok(res[provider], provider)
    # All three structured provider replies take the same finished pipeline and match verbatim
    assert res["claude"] == res["gemini"] == res["openai"]


# --- fix round 1: one code-span rule in js/ui/code-spans.js ---------------------------------

import re  # noqa: E402

_TOKENIZER_DEF = re.compile(
    r"function\s+_?(tokenizeInlineCodeSpans|splitFencedBlocks)\b"
    r"|\b_?(tokenizeInlineCodeSpans|splitFencedBlocks)\s*[:=]\s*(function\b|\([^)]*\)\s*=>|\w+\s*=>)"
)


def _read(*parts: str) -> str:
    return REPO_ROOT.joinpath(*parts).read_text(encoding="utf-8")


def test_one_code_span_rule_for_both_views():
    """Inputs table (second writer): the rule lives once, in js/ui/code-spans.js; both views read it."""
    shared = _read("js", "ui", "code-spans.js")
    assert len(_TOKENIZER_DEF.findall(shared)) == 2, "code-spans.js must define tokenizeInlineCodeSpans and splitFencedBlocks once each"
    assert "window.CodeSpans" in shared
    for rel in (("js", "components", "format-pipeline.js"), ("js", "ui", "streaming-renderer.js")):
        src = _read(*rel)
        own = [m.group(0) for m in _TOKENIZER_DEF.finditer(src)]
        assert not own, f"{'/'.join(rel)} carries its own code-span tokenizer: {own!r}"
        assert "CodeSpans" in src, f"{'/'.join(rel)} does not read window.CodeSpans"
    html = _read("index.html")
    cs = html.find('<script src="js/ui/code-spans.js"></script>')
    sr = html.find('<script src="js/ui/streaming-renderer.js"></script>')
    assert cs != -1 and sr != -1 and cs < sr and not html[cs:sr].split("</script>", 1)[1].strip(), (
        "index.html must load js/ui/code-spans.js right before streaming-renderer.js"
    )


def test_a_missing_code_spans_module_shows_plain_text():
    """Inputs table (missing): no js/ui/code-spans.js -> both views show the reply as plain text, never throw."""
    res = _run_node({"mode": "both", "text": LA_FIXTURE, "withoutCodeSpans": True})
    for label in ("finished", "streaming"):
        info = _inspect(res[label])
        assert info.code_open_count == 0 and info.unclosed_code == 0, f"{label}: {res[label]!r}"
        # The finished view's markdown pass may read the last backslash before a backtick as an escape;
        # the path's words stay on screen and nothing is boxed or swallowed.
        assert "E:\\switch\\breeze" in info.outside_text, f"{label}: path text lost: {res[label]!r}"
        assert "First paragraph after the path." in info.outside_text
        assert "Second paragraph after the path." in info.outside_text
