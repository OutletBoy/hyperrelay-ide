/*
 * linkfix -- a link in a reply shows its words and opens in a new tab: page tests.
 *
 * Plan: docs/PLANS/ide-product/2026-11-14-linkfix-links-show-and-open-in-a-new-tab.md
 *
 * Runs the real js/ui/markdown-links.js (renderLink), js/ui/chat-render.js
 * (ChatRenderer.formatAIResponseSafe), and js/components/format-pipeline.js
 * (formatAIResponse, formatAIResponseSafe) under node with a small fake marked
 * that calls the renderer both the way marked v5+ does (one token object with
 * href, title, text, tokens, and this.parser.parseInline) and the way older
 * versions do (three arguments: href, title, text).
 *
 * Run: node --test tests/test_linkfix_ui.js (called from tests/test_linkfix.py)
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');
const { pathToFileURL } = require('url');

const ROOT = path.join(__dirname, '..');
const modUrl = (...p) => pathToFileURL(path.join(ROOT, ...p)).href;

// Minimal DOM globals required by chat-render.js and format-pipeline.js on import
global.window = global;
global.document = {
    fonts: { ready: Promise.resolve() },
    createElement() {
        return {
            className: '',
            dataset: {},
            style: {},
            setAttribute() {},
            getAttribute() { return null; },
            appendChild() {},
            querySelector() { return null; },
            querySelectorAll() { return []; },
            addEventListener() {}
        };
    },
    getElementById() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    addEventListener() {}
};
global.addEventListener = () => {};
global.setTimeout = () => 0;

function escHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}

/**
 * Build a fresh fake `marked` instance.
 * mode = 'token' (marked v5+ single token object) or 'legacy' (pre-v5 3 args).
 * Starts with marked's default link renderer (<a href="...">text</a>, no target),
 * so any path that forgets marked.use({ renderer: { link: renderLink } }) fails.
 */
function makeFakeMarked(mode = 'token') {
    class Renderer {
        constructor() {
            this.parser = {
                parseInline(tokens) {
                    if (!Array.isArray(tokens)) {
                        throw new TypeError('tokens must be an array');
                    }
                    return tokens
                        .map((t) => (t && typeof t.text === 'string' ? escHtml(t.text) : ''))
                        .join('');
                }
            };
        }
        link(tokenOrHref, title, text) {
            const isObj = tokenOrHref && typeof tokenOrHref === 'object';
            const href = isObj ? (tokenOrHref.href || '') : (tokenOrHref || '');
            const ttl = isObj ? (tokenOrHref.title || '') : (title || '');
            const body = isObj
                ? (this.parser && Array.isArray(tokenOrHref.tokens)
                    ? this.parser.parseInline(tokenOrHref.tokens)
                    : (tokenOrHref.text || ''))
                : (text || '');
            const titleAttr = ttl ? ` title="${ttl}"` : '';
            return `<a href="${href}"${titleAttr}>${body}</a>`;
        }
    }

    let activeRenderer = new Renderer();
    let activeOptions = {};

    function callLink(href, title, text) {
        if (mode === 'legacy') {
            return activeRenderer.link.call(activeRenderer, href, title, text);
        }
        const token = {
            type: 'link',
            raw: `[${text}](${href})`,
            href,
            title: title || null,
            text,
            tokens: text ? [{ type: 'text', raw: text, text }] : []
        };
        return activeRenderer.link.call(activeRenderer, token);
    }

    return {
        Renderer,
        setOptions(opts) {
            activeOptions = Object.assign({}, activeOptions, opts || {});
            if (opts && opts.renderer) {
                activeRenderer = opts.renderer;
                if (!activeRenderer.parser) {
                    activeRenderer.parser = new Renderer().parser;
                }
            }
        },
        use(ext) {
            if (ext && ext.renderer) {
                if (!activeRenderer) activeRenderer = new Renderer();
                Object.assign(activeRenderer, ext.renderer);
            }
        },
        parse(src) {
            let text = String(src || '');
            const codeSlots = [];

            // 1. Protect fenced code blocks and inline code spans (marked's own rule)
            text = text.replace(/```([\s\S]*?)```/g, (_, code) => {
                const key = `\u0000CODE_${codeSlots.length}\u0000`;
                codeSlots.push(`<pre><code>${escHtml(code.trim())}</code></pre>`);
                return key;
            });
            text = text.replace(/`([^`]+)`/g, (_, code) => {
                const key = `\u0000CODE_${codeSlots.length}\u0000`;
                codeSlots.push(`<code>${escHtml(code)}</code>`);
                return key;
            });

            // 2. Parse markdown links [text](href "optional title")
            const linkSlots = [];
            text = text.replace(/\[([^\]]*)\]\(([^)]*)\)/g, (_, label, rawInner) => {
                const trimmed = rawInner.trim();
                let href = trimmed;
                let title = null;
                const titleMatch = trimmed.match(/^(\S+?)\s+"((?:\\"|[^"])*)"$/);
                if (titleMatch) {
                    href = titleMatch[1];
                    title = titleMatch[2].replace(/\\"/g, '"');
                }
                const html = callLink(href, title, label);
                const key = `\u0000LINK_${linkSlots.length}\u0000`;
                linkSlots.push(html);
                return key;
            });

            // 3. Parse bare URLs (autolinks) outside code spans and explicit links
            text = text.replace(/https?:\/\/[^\s<")]+/g, (url) => {
                return callLink(url, null, url);
            });

            // 4. Restore link and code placeholders
            linkSlots.forEach((html, i) => {
                text = text.split(`\u0000LINK_${i}\u0000`).join(html);
            });
            codeSlots.forEach((html, i) => {
                text = text.split(`\u0000CODE_${i}\u0000`).join(html);
            });

            return `<p>${text}</p>`;
        }
    };
}

let renderLink;
let ChatRenderer;
let formatAIResponse;
let formatAIResponseSafe;
let _renderWebSearchResult;

test.before(async () => {
    ({ renderLink } = await import(modUrl('js', 'ui', 'markdown-links.js')));
    ({ ChatRenderer } = await import(modUrl('js', 'ui', 'chat-render.js')));
    ({ formatAIResponse, formatAIResponseSafe } = await import(modUrl('js', 'components', 'format-pipeline.js')));
    ({ _renderWebSearchResult } = await import(modUrl('js', 'ui', 'content-renderers', 'web-search-result.js')));
});

test('test_words_not_undefined', () => {
    // P1 reproduction: the pre-fix 3-arg renderer.link given a v5+ token object
    const oldBrokenLink = function (href, title, text) {
        const titleAttr = title ? ` title="${title}"` : '';
        const isExternal = /^https?:\/\//i.test(href);
        const target = isExternal ? ' target="_blank" rel="noopener noreferrer"' : '';
        const cssClass = isExternal ? ' class="citation-link"' : '';
        return `<a href="${href}"${titleAttr}${target}${cssClass}>${text}</a>`;
    };
    const sampleToken = {
        type: 'link',
        href: 'https://example.com/docs',
        title: null,
        text: 'Read the docs',
        tokens: [{ type: 'text', text: 'Read the docs' }]
    };
    assert.equal(oldBrokenLink(sampleToken), '<a href="[object Object]">undefined</a>');

    // L1: renderLink shows the link's own words and opens https in a new tab
    const ctx = {
        parser: {
            parseInline(tokens) {
                return tokens.map((t) => t.text).join('');
            }
        }
    };
    const directHtml = renderLink.call(ctx, sampleToken);
    assert.equal(
        directHtml,
        '<a href="https://example.com/docs" target="_blank" rel="noopener noreferrer">Read the docs</a>'
    );
    assert.doesNotMatch(directHtml, /undefined|\[object Object\]/);

    // L2 path 1: live reply (ChatRenderer.formatAIResponseSafe) with a fresh marked
    global.marked = makeFakeMarked('token');
    const liveHtml = ChatRenderer.formatAIResponseSafe('Visit [Read the docs](https://example.com/docs)', 'msg-1');
    assert.match(
        liveHtml,
        /<a href="https:\/\/example\.com\/docs" target="_blank" rel="noopener noreferrer">Read the docs<\/a>/
    );
    assert.doesNotMatch(liveHtml, /undefined|\[object Object\]/);

    // L2 path 2: reloaded history (format-pipeline.js formatAIResponse) with a fresh marked
    global.marked = makeFakeMarked('token');
    const reloadHtml = formatAIResponse('Visit [Read the docs](https://example.com/docs)', 'msg-1');
    assert.match(
        reloadHtml,
        /<a href="https:\/\/example\.com\/docs" target="_blank" rel="noopener noreferrer">Read the docs<\/a>/
    );
    assert.doesNotMatch(reloadHtml, /undefined|\[object Object\]/);
});

test('test_old_and_new_token_forms', () => {
    // 1. New token form using this.parser.parseInline(token.tokens)
    const parserCtx = {
        parser: {
            parseInline(tokens) {
                return tokens.map((t) => (t.type === 'strong' ? `<strong>${t.text}</strong>` : t.text)).join('');
            }
        }
    };
    assert.equal(
        renderLink.call(parserCtx, {
            href: 'https://example.com/new',
            title: 'New Title',
            text: 'Fallback words',
            tokens: [{ type: 'strong', text: 'Parsed words' }]
        }),
        '<a href="https://example.com/new" title="New Title" target="_blank" rel="noopener noreferrer"><strong>Parsed words</strong></a>'
    );

    // 2. Torn token with no `tokens` array -> falls back to `token.text`
    assert.equal(
        renderLink.call(parserCtx, {
            href: 'https://example.com/notokens',
            title: null,
            text: 'From text field'
        }),
        '<a href="https://example.com/notokens" target="_blank" rel="noopener noreferrer">From text field</a>'
    );

    // 3. Failure part-way: parseInline throws -> falls back to `token.text`
    const throwingCtx = {
        parser: {
            parseInline() {
                throw new Error('parseInline failed mid-token');
            }
        }
    };
    assert.equal(
        renderLink.call(throwingCtx, {
            href: 'https://example.com/throw',
            title: 'Recovered',
            text: 'Recovered words',
            tokens: [{ type: 'text', text: 'Ignored' }]
        }),
        '<a href="https://example.com/throw" title="Recovered" target="_blank" rel="noopener noreferrer">Recovered words</a>'
    );

    // 4. Old three-argument form: renderLink(href, title, text)
    assert.equal(
        renderLink('https://example.com/old', 'Old Title', 'Old words'),
        '<a href="https://example.com/old" title="Old Title" target="_blank" rel="noopener noreferrer">Old words</a>'
    );
    assert.equal(
        renderLink('http://example.com/http', null, 'Plain HTTP'),
        '<a href="http://example.com/http" target="_blank" rel="noopener noreferrer">Plain HTTP</a>'
    );
    assert.equal(
        renderLink('mailto:person@example.com', null, 'Email us'),
        '<a href="mailto:person@example.com" target="_blank" rel="noopener noreferrer">Email us</a>'
    );

    // 5. #anchor and relative links stay in the tab (no target="_blank")
    const anchorHtml = renderLink({ href: '#section-2', text: 'Jump to section' });
    assert.equal(anchorHtml, '<a href="#section-2">Jump to section</a>');
    assert.doesNotMatch(anchorHtml, /target=/);

    const relHtml = renderLink('/docs/guide.md', null, 'Project Guide');
    assert.equal(relHtml, '<a href="/docs/guide.md">Project Guide</a>');
    assert.doesNotMatch(relHtml, /target=/);

    const dotRelHtml = renderLink({ href: 'rebuild/frontend/index-html.md', text: 'Index Guide' });
    assert.equal(dotRelHtml, '<a href="rebuild/frontend/index-html.md">Index Guide</a>');
    assert.doesNotMatch(dotRelHtml, /target=/);

    // 6. Both pipelines also work when marked calls the old 3-arg form
    global.marked = makeFakeMarked('legacy');
    assert.match(
        ChatRenderer.formatAIResponseSafe('[Legacy Live](https://example.com/leg)', 'm-leg'),
        /<a href="https:\/\/example\.com\/leg" target="_blank" rel="noopener noreferrer">Legacy Live<\/a>/
    );
    global.marked = makeFakeMarked('legacy');
    assert.match(
        formatAIResponse('[Legacy Reload](https://example.com/leg2)', 'm-leg2'),
        /<a href="https:\/\/example\.com\/leg2" target="_blank" rel="noopener noreferrer">Legacy Reload<\/a>/
    );
});

test('test_link_without_href_is_text', () => {
    // Token form with missing, empty, whitespace, or non-string href -> words as plain text
    for (const badHref of [undefined, null, '', '   ', 42, false, {}]) {
        const out = renderLink({ href: badHref, text: 'Just words' });
        assert.equal(out, 'Just words');
        assert.doesNotMatch(out, /<a\b/i);
    }

    // Old three-argument call with non-string or empty href -> words as plain text
    for (const badHref of [undefined, null, '', '   ', 99, true]) {
        const out = renderLink(badHref, 'Title ignored', 'Three arg words');
        assert.equal(out, 'Three arg words');
        assert.doesNotMatch(out, /<a\b/i);
    }

    // Markdown [words]() through both pipelines renders plain text, not an empty <a>
    global.marked = makeFakeMarked('token');
    const liveOut = ChatRenderer.formatAIResponseSafe('Read [missing link]() here', 'm-nohref');
    assert.match(liveOut, /Read missing link here/);
    assert.doesNotMatch(liveOut, /<a\b/i);

    global.marked = makeFakeMarked('token');
    const reloadOut = formatAIResponse('Read [missing link]() here', 'm-nohref');
    assert.match(reloadOut, /Read missing link here/);
    assert.doesNotMatch(reloadOut, /<a\b/i);
});

test('test_empty_words_show_url', () => {
    const url = 'https://example.com/path?a=1&b=2';
    const expected = '<a href="https://example.com/path?a=1&amp;b=2" target="_blank" rel="noopener noreferrer">https://example.com/path?a=1&amp;b=2</a>';

    // Token form with empty or whitespace-only words
    assert.equal(renderLink({ href: url, text: '', tokens: [] }), expected);
    assert.equal(renderLink({ href: url, text: '   ', tokens: [] }), expected);

    // Old three-argument form with empty or whitespace-only words
    assert.equal(renderLink(url, null, ''), expected);
    assert.equal(renderLink(url, null, '  '), expected);

    // Through both pipelines: [](https://example.com/empty)
    global.marked = makeFakeMarked('token');
    assert.match(
        ChatRenderer.formatAIResponseSafe('[](https://example.com/empty)', 'm-empty'),
        /<a href="https:\/\/example\.com\/empty" target="_blank" rel="noopener noreferrer">https:\/\/example\.com\/empty<\/a>/
    );
    global.marked = makeFakeMarked('token');
    assert.match(
        formatAIResponse('[](https://example.com/empty)', 'm-empty'),
        /<a href="https:\/\/example\.com\/empty" target="_blank" rel="noopener noreferrer">https:\/\/example\.com\/empty<\/a>/
    );
});

test('test_huge_url_escaped', () => {
    const pad = 'x'.repeat(10240);
    const hugeUrl = `https://example.com/${pad}?q="quote"&tag=<script>&apos='1'`;
    const trickyTitle = 'a "quote" & <tag>';

    const html = renderLink({
        href: hugeUrl,
        title: trickyTitle,
        text: 'Huge link'
    });

    assert.ok(html.length > 10240);
    assert.match(html, /^<a href="https:\/\/example\.com\/x{10240}\?q=&quot;quote&quot;&amp;tag=&lt;script&gt;&amp;apos=&#039;1&#039;" title="a &quot;quote&quot; &amp; &lt;tag&gt;" target="_blank" rel="noopener noreferrer">Huge link<\/a>$/);

    // Edge-case hunt: [text](https://x.com "a \"quote\"") escapes the title
    global.marked = makeFakeMarked('token');
    const mdHtml = ChatRenderer.formatAIResponseSafe('[text](https://x.com "a \\"quote\\"")', 'm-quote');
    assert.match(
        mdHtml,
        /<a href="https:\/\/x\.com" title="a &quot;quote&quot;" target="_blank" rel="noopener noreferrer">text<\/a>/
    );
});

test('test_unsafe_scheme_is_text', () => {
    const unsafeUrls = [
        'javascript:alert(1)',
        'JAVASCRIPT:alert(1)',
        'JaVaScRiPt:alert(1)',
        '   javascript:alert(1)',
        '\t\njavascript:alert(1)',
        'java\tscript:alert(1)',
        'java\nscript:alert(1)',
        '&#106;avascript:alert(1)',
        '&#x6a;avascript:alert(1)',
        '&#x6A;avascript:alert(1)',
        '&#0000106avascript:alert(1)',
        'javascript&#58;alert(1)',
        'javascript&#x3a;alert(1)',
        'javascript&colon;alert(1)',
        'java&#x09;script:alert(1)',
        'javascript%3aalert(1)',
        '%6a%61%76%61%73%63%72%69%70%74:alert(1)',
        'data:text/html,<script>alert(1)</script>',
        'DATA:text/plain;base64,SGVsbG8=',
        '   data:text/html,hi',
        '&#100;ata:text/html,hi',
        'vbscript:msgbox(1)',
        'VBSCRIPT:Execute("x")',
        '  vbscript:msgbox(1)',
        '&#118;bscript:msgbox(1)'
    ];

    for (const bad of unsafeUrls) {
        const tokOut = renderLink({ href: bad, title: 'bad', text: 'Click me' });
        assert.equal(tokOut, 'Click me', `token form should reject ${bad}`);
        assert.doesNotMatch(tokOut, /<a\b|href=/i);

        const legacyOut = renderLink(bad, 'bad', 'Click me');
        assert.equal(legacyOut, 'Click me', `3-arg form should reject ${bad}`);
        assert.doesNotMatch(legacyOut, /<a\b|href=/i);
    }

    // Both pipelines render javascript: links as plain text
    global.marked = makeFakeMarked('token');
    const liveUnsafe = ChatRenderer.formatAIResponseSafe('[Trap](javascript:alert(1))', 'm-unsafe');
    assert.doesNotMatch(liveUnsafe, /<a\b|javascript:/i);
    assert.match(liveUnsafe, /Trap/);

    global.marked = makeFakeMarked('token');
    const reloadUnsafe = formatAIResponseSafe('[Trap](javascript:alert(1))', 'm-unsafe');
    assert.doesNotMatch(reloadUnsafe, /<a\b|javascript:/i);
    assert.match(reloadUnsafe, /Trap/);
});

test('test_code_span_link_untouched', () => {
    const sample = 'Inline `[not a link](https://example.com)` and `https://example.com/bare` plus:\n```\n[block](https://example.com/block)\n```';

    global.marked = makeFakeMarked('token');
    const liveHtml = ChatRenderer.formatAIResponseSafe(sample, 'm-code');
    assert.doesNotMatch(liveHtml, /<a\b/i);
    assert.match(liveHtml, /<code>\[not a link\]\(https:\/\/example\.com\)<\/code>/);
    assert.match(liveHtml, /<code>https:\/\/example\.com\/bare<\/code>/);

    global.marked = makeFakeMarked('token');
    const reloadHtml = formatAIResponse(sample, 'm-code');
    assert.doesNotMatch(reloadHtml, /<a\b/i);
    assert.match(reloadHtml, /<code>\[not a link\]\(https:\/\/example\.com\)<\/code>/);
});

test('test_autolink_new_tab', () => {
    const bare = 'https://example.com/autolink';

    // Direct token call (marked's autolink token shape)
    assert.equal(
        renderLink({
            type: 'link',
            raw: bare,
            href: bare,
            title: null,
            text: bare,
            tokens: [{ type: 'text', raw: bare, text: bare }]
        }),
        '<a href="https://example.com/autolink" target="_blank" rel="noopener noreferrer">https://example.com/autolink</a>'
    );

    // Live reply path
    global.marked = makeFakeMarked('token');
    const liveHtml = ChatRenderer.formatAIResponseSafe(`Bare URL: ${bare}`, 'm-auto');
    assert.match(
        liveHtml,
        /<a href="https:\/\/example\.com\/autolink" target="_blank" rel="noopener noreferrer">https:\/\/example\.com\/autolink<\/a>/
    );

    // Reloaded history path (both formatAIResponse and formatAIResponseSafe)
    global.marked = makeFakeMarked('token');
    const reloadHtml = formatAIResponseSafe(`Bare URL: ${bare}`, 'm-auto');
    assert.match(
        reloadHtml,
        /<a href="https:\/\/example\.com\/autolink" target="_blank" rel="noopener noreferrer">https:\/\/example\.com\/autolink<\/a>/
    );
});

test('test_no_network_fallback_and_citation_renderer_untouched', () => {
    // When marked fails to load (no network), plain-text fallback stays
    global.marked = undefined;
    const fallbackHtml = ChatRenderer.formatAIResponseSafe('Line 1 & <tag>\nLine 2', 'm-nonet');
    assert.equal(fallbackHtml, 'Line 1 &amp; &lt;tag&gt;<br>Line 2');

    // Web search citation renderer keeps its own citation-link markup
    const searchCard = _renderWebSearchResult(
        'Answer text\nSources:\n(1) [example.com](https://example.com/source)',
        'tool-1',
        ''
    );
    assert.match(
        searchCard,
        /<a href="https:\/\/example\.com\/source" target="_blank" rel="noopener noreferrer" class="citation-link[^"]*">/
    );
});

test('test_link_renderer_registered_once', () => {
    // marked.use() wraps the previous renderer each call: registering on every
    // reply would grow a wrapper chain for the life of the page.
    global.marked = makeFakeMarked('token');
    let uses = 0;
    const realUse = global.marked.use.bind(global.marked);
    global.marked.use = (ext) => { uses += 1; return realUse(ext); };
    ChatRenderer.formatAIResponseSafe('[a](https://example.com/a)', 'm-once-1');
    ChatRenderer.formatAIResponseSafe('[b](https://example.com/b)', 'm-once-2');
    formatAIResponseSafe('[c](https://example.com/c)', 'm-once-3');
    assert.equal(uses, 1);
});
