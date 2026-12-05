// ANTI-MONOLITH: EXEMPT -- comprehensive tool-result-card test suite (Groups 1-15 covering schema, render branches, mount/resolve, multi-card, ADR-004 quality bar, Wave3a/T3 finalize-pass regression, Wave3a-Ext param extraction, Hotfix-1 chip-persistence, Wave 3e rich web-search-result card). Annotation applied 2026-05-02 by Lead Architect via Planner proxy per CLAUDE.md §9 exemption clause.

/**
 * Tool Result Card -- Test Suite
 *
 * Wave 3a Sprint 3L-Recap-UI Task 1.
 *
 * Coverage (target 15-30 tests):
 *   1. Module surface (4 tests)
 *   2. renderToolResultCardHtml -- success state (4 tests)
 *   3. renderToolResultCardHtml -- error state (3 tests)
 *   4. renderToolResultCardHtml -- empty content state (2 tests)
 *   5. HTML escaping safety (3 tests)
 *   6. mountToolResultCard / resolveToolResultCard correlation (4 tests)
 *   7. Multi-card-per-turn isolation (2 tests)
 *   8. ADR-004 quality bar -- structural assertions (4 tests)
 *
 * Run: node tests/test_tool_result_card.js
 */

const fs = require('fs');
const path = require('path');

// ============================================================================
// Minimal DOM shim for Node.js (mirrors tests/test_phase_27_error_handler.js)
// ============================================================================

let _docElements = {};

const mockElement = (tag, id) => {
    const el = {
        tagName: (tag || 'DIV').toUpperCase(),
        id: id || '',
        className: '',
        textContent: '',
        innerHTML: '',
        style: {},
        children: [],
        parentNode: null,
        _attributes: {},
        _listeners: {},
        setAttribute(k, v) { this._attributes[k] = v; },
        getAttribute(k) { return this._attributes[k] != null ? this._attributes[k] : null; },
        hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attributes, k); },
        appendChild(child) {
            child.parentNode = this;
            this.children.push(child);
            if (child.id) _docElements[child.id] = child;
            return child;
        },
        removeChild(child) {
            const idx = this.children.indexOf(child);
            if (idx !== -1) this.children.splice(idx, 1);
            if (child.id && _docElements[child.id] === child) delete _docElements[child.id];
            child.parentNode = null;
        },
        remove() { if (this.parentNode) this.parentNode.removeChild(this); },
        addEventListener(event, fn) {
            if (!this._listeners[event]) this._listeners[event] = [];
            this._listeners[event].push(fn);
        },
        insertAdjacentHTML(pos, html) {
            // Minimal shim: parse the FIRST top-level <div ...> in the html
            // (note: html may have leading whitespace).  Captures id, class,
            // and data-* attributes from that element only.
            const idMatch = html.match(/<div[^>]*\bid=["']([^"']+)["']/);
            const classMatch = html.match(/<div[^>]*\bclass=["']([^"']+)["']/);
            const dataAttrs = {};
            const dataMatches = html.matchAll(/\bdata-([a-z0-9-]+)=["']([^"']*)["']/g);
            for (const m of dataMatches) { dataAttrs[m[1]] = m[2]; }
            const child = mockElement('DIV', idMatch ? idMatch[1] : '');
            child.className = classMatch ? classMatch[1] : '';
            child.innerHTML = html;
            for (const [k, v] of Object.entries(dataAttrs)) {
                child.setAttribute('data-' + k, v);
            }
            // Position semantics:
            //   beforebegin -> insert into this.parentNode before this
            //   afterbegin  -> insert as first child of this
            //   beforeend   -> append as last child of this (default)
            //   afterend    -> insert into this.parentNode after this
            const insertIntoParentAt = (target, offset) => {
                const parent = target.parentNode;
                if (!parent) {
                    // Fallback: append on self if detached
                    this.appendChild(child);
                    return;
                }
                child.parentNode = parent;
                const idx = parent.children.indexOf(target);
                const insertIdx = idx === -1 ? parent.children.length : idx + offset;
                parent.children.splice(insertIdx, 0, child);
                if (child.id) _docElements[child.id] = child;
            };
            if (pos === 'beforebegin') {
                insertIntoParentAt(this, 0);
            } else if (pos === 'afterend') {
                insertIntoParentAt(this, 1);
            } else if (pos === 'afterbegin') {
                child.parentNode = this;
                this.children.unshift(child);
                if (child.id) _docElements[child.id] = child;
            } else {
                // beforeend (default)
                this.appendChild(child);
            }
            return child;
        },
        querySelector(sel) {
            // Class selector
            if (sel.startsWith('.')) {
                const cls = sel.slice(1);
                for (const c of this.children) {
                    if (c.className && c.className.indexOf(cls) !== -1) return c;
                    const inner = c.querySelector ? c.querySelector(sel) : null;
                    if (inner) return inner;
                }
                return null;
            }
            // ID selector
            if (sel.startsWith('#')) {
                return _docElements[sel.slice(1)] || null;
            }
            // Tag selector
            for (const c of this.children) {
                if (c.tagName && c.tagName.toLowerCase() === sel.toLowerCase()) return c;
                const inner = c.querySelector ? c.querySelector(sel) : null;
                if (inner) return inner;
            }
            return null;
        },
        querySelectorAll(sel) {
            const results = [];
            const search = (node) => {
                if (sel.startsWith('.')) {
                    const cls = sel.slice(1);
                    if (node.className && node.className.indexOf(cls) !== -1) results.push(node);
                }
                if (node.children) node.children.forEach(search);
            };
            search(this);
            return results;
        },
        classList: {
            _classes: new Set(),
            add(c) { this._classes.add(c); },
            remove(c) { this._classes.delete(c); },
            contains(c) { return this._classes.has(c); }
        }
    };
    return el;
};

const headEl = mockElement('HEAD', '');
const mockDocument = {
    getElementById(id) { return _docElements[id] || null; },
    createElement(tag) { return mockElement(tag); },
    head: headEl,
    body: mockElement('BODY', ''),
    querySelectorAll() { return []; }
};

const mockWindow = {
    matchMedia(_query) {
        return { matches: false, addEventListener() {}, removeEventListener() {} };
    }
};

global.document = mockDocument;
global.window = mockWindow;
global.requestAnimationFrame = (fn) => setTimeout(fn, 0);
global.setTimeout = setTimeout;

// ============================================================================
// FDC sibling-loader helper
//
// file-diff-card.js (S12 Wave 3 Task 3-1) was decomposed into three files:
//   file-diff-card.js             -- main rendering + applyRevertAction (<=900 LOC)
//   file-diff-card-revert-state.js -- revert surface renderers + state helpers
//   file-diff-card-path-chips.js   -- path-chip activation + click delegation
//
// The eval-based test harness cannot resolve ES module import statements, so
// each load site must:
//   1. eval the revert-state sibling (export-stripped), then copy its symbols
//      from window.FileDiffCardRevertState to global.* so they survive in scope.
//   2. eval the path-chips sibling (export-stripped), then copy its symbols
//      from window.FileDiffCardPathChips to global.*.
//   3. eval the main file with both import blocks stripped (replaced with comments).
//
// This helper encapsulates that 3-step sequence.  'use strict' in this file
// prevents eval from hoisting to the outer scope, so the window-shim path is
// mandatory for cross-eval symbol transfer.
// ============================================================================

function loadFdcWithSiblings() {
    // -- Step 1: revert-state sibling ------------------------------------------
    const rsPath = path.join(__dirname, '..', 'js', 'components', 'file-diff-card-revert-state.js');
    let rsSrc = fs.readFileSync(rsPath, 'utf-8');
    rsSrc = rsSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
    rsSrc = rsSrc.replace(/export\s*\{[\s\S]*?\};?/g, '');
    eval(rsSrc);
    const _rs = global.window.FileDiffCardRevertState || {};
    global.fdcReducedMotionActive      = _rs.fdcReducedMotionActive;
    global.fdcReducedMotionAttr        = _rs.fdcReducedMotionAttr;
    global.fdcReducedMotionClass       = _rs.fdcReducedMotionClass;
    global.fdcBasename                 = _rs.fdcBasename;
    global.fdcRenderRevertSlot         = _rs.fdcRenderRevertSlot;
    global.fdcRenderRevertButton       = _rs.fdcRenderRevertButton;
    global.fdcRenderConfirmSurface     = _rs.fdcRenderConfirmSurface;
    global.fdcRenderLoadingSurface     = _rs.fdcRenderLoadingSurface;
    global.fdcRenderNoHistorySurface   = _rs.fdcRenderNoHistorySurface;
    global.fdcRenderBlockSurface       = _rs.fdcRenderBlockSurface;
    global.fdcRenderFileMissingSurface = _rs.fdcRenderFileMissingSurface;
    global.fdcRenderGenericErrorSurface = _rs.fdcRenderGenericErrorSurface;
    global.fdcGetFooterEl              = _rs.fdcGetFooterEl;
    global.fdcGetSessionId             = _rs.fdcGetSessionId;
    global.fdcSetFooterHtml            = _rs.fdcSetFooterHtml;
    global.fdcRenderRevertButtonHtml   = _rs.fdcRenderRevertButtonHtml;
    global.fdcRenderConfirmHtml        = _rs.fdcRenderConfirmHtml;
    global.fdcDispatchResponse         = _rs.fdcDispatchResponse;
    global.fdcCountAdditionsFromDom    = _rs.fdcCountAdditionsFromDom;
    global.fdcBuildCardPreviewPayload  = _rs.fdcBuildCardPreviewPayload;
    global.fdcResolveModalConstructor  = _rs.fdcResolveModalConstructor;

    // -- Step 2: path-chips sibling --------------------------------------------
    const pcPath = path.join(__dirname, '..', 'js', 'components', 'file-diff-card-path-chips.js');
    let pcSrc = fs.readFileSync(pcPath, 'utf-8');
    pcSrc = pcSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
    pcSrc = pcSrc.replace(/export\s*\{[\s\S]*?\};?/g, '');
    eval(pcSrc);
    const _pc = global.window.FileDiffCardPathChips || {};
    global.fdcFindChipFromTarget        = _pc.fdcFindChipFromTarget;
    global.fdcOpenPathInEditor          = _pc.fdcOpenPathInEditor;
    global.handleFdcPathChipActivation  = _pc.handleFdcPathChipActivation;
    global.fdcInstallPathChipDelegation = _pc.fdcInstallPathChipDelegation;
    global.fdcInstallClickDelegation    = _pc.fdcInstallClickDelegation;

    // -- Step 3: main file with import blocks stripped -------------------------
    const fdcPath = path.join(__dirname, '..', 'js', 'components', 'file-diff-card.js');
    let fdcSrc = fs.readFileSync(fdcPath, 'utf-8');
    fdcSrc = fdcSrc.replace(
        /import\s*\{[\s\S]*?\}\s*from\s*['"]\.\/file-diff-card-revert-state\.js['"];?/,
        '// (revert-state imports resolved from sibling eval above)'
    );
    fdcSrc = fdcSrc.replace(
        /import\s*\{[\s\S]*?\}\s*from\s*['"]\.\/file-diff-card-path-chips\.js['"];?/,
        '// (path-chips imports resolved from sibling eval above)'
    );
    fdcSrc = fdcSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
    fdcSrc = fdcSrc.replace(/export\s*\{[\s\S]*?\};?/g, '');
    eval(fdcSrc);
}

// Load the module under test
const modulePath = path.join(__dirname, '..', 'js', 'components', 'tool-result-card.js');
const moduleSrc = fs.readFileSync(modulePath, 'utf-8');
// Strip ES module export keywords so eval() can run the source verbatim in CJS.
//   - `export function ...`  -> `function ...`
//   - `export const ...`     -> `const ...`
//   - `export { foo, bar };` -> ``  (named-list re-export -- safe to drop;
//                                    window.ToolResultCardRenderer assignment
//                                    below the export carries the surface.)
let cjsSrc = moduleSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
cjsSrc = cjsSrc.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
eval(cjsSrc);

const ToolResultCardRenderer = global.window.ToolResultCardRenderer;

// Load file-diff-card.js (with siblings) at module level so module-private
// helpers (e.g. fdcGetSessionId) are accessible in the top-level scope for
// Group 18 tests. Groups 16, 17, 19, and 23 also call loadFdcWithSiblings()
// inside their callbacks to re-eval into a clean per-group scope.
loadFdcWithSiblings();

// ============================================================================
// Test runner
// ============================================================================

let passed = 0;
let failed = 0;
let totalTests = 0;
const failures = [];

function assert(condition, message) {
    totalTests++;
    if (condition) {
        passed++;
        process.stdout.write(`  ok ${message}\n`);
    } else {
        failed++;
        failures.push(message);
        process.stdout.write(`  FAIL ${message}\n`);
    }
}

function assertEqual(actual, expected, message) {
    totalTests++;
    if (actual === expected) {
        passed++;
        process.stdout.write(`  ok ${message}\n`);
    } else {
        failed++;
        const detail = `${message} -- expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`;
        failures.push(detail);
        process.stdout.write(`  FAIL ${detail}\n`);
    }
}

function assertIncludes(haystack, needle, message) {
    totalTests++;
    if (typeof haystack === 'string' && haystack.indexOf(needle) !== -1) {
        passed++;
        process.stdout.write(`  ok ${message}\n`);
    } else {
        failed++;
        const detail = `${message} -- "${needle}" not found in "${String(haystack).slice(0, 200)}"`;
        failures.push(detail);
        process.stdout.write(`  FAIL ${detail}\n`);
    }
}

function assertNotIncludes(haystack, needle, message) {
    totalTests++;
    if (typeof haystack === 'string' && haystack.indexOf(needle) === -1) {
        passed++;
        process.stdout.write(`  ok ${message}\n`);
    } else {
        failed++;
        const detail = `${message} -- found unexpected "${needle}" in output`;
        failures.push(detail);
        process.stdout.write(`  FAIL ${detail}\n`);
    }
}

async function group(name, fn) {
    process.stdout.write(`\n-- ${name} --\n`);
    await fn();
}

// ============================================================================
// Test groups
// ============================================================================

(async function runAllTests() {

await group('1. Module surface', () => {
    assert(typeof ToolResultCardRenderer === 'object',
        '1.1 window.ToolResultCardRenderer is exposed');
    assert(typeof ToolResultCardRenderer.renderToolResultCardHtml === 'function',
        '1.2 renderToolResultCardHtml export exists');
    assert(typeof ToolResultCardRenderer.mountToolResultCard === 'function',
        '1.3 mountToolResultCard export exists');
    assert(typeof ToolResultCardRenderer.resolveToolResultCard === 'function',
        '1.4 resolveToolResultCard export exists');
});

await group('2. Success-state render', () => {
    const html = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_001',
        toolName: 'read_file',
        toolInput: { path: '/tmp/x.txt' },
        content: 'file contents here',
        isError: false,
        state: 'complete'
    });

    assertIncludes(html, 'data-tool-use-id="tu_001"', '2.1 carries data-tool-use-id attribute');
    assertIncludes(html, 'read_file', '2.2 includes tool name');
    assertIncludes(html, 'Complete', '2.3 status line reads Complete on success');
    assertIncludes(html, 'file contents here', '2.4 output content rendered in card');
});

await group('3. Error-state render', () => {
    const html = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_err',
        toolName: 'execute_shell',
        toolInput: { cmd: 'rm -rf /' },
        content: 'permission denied',
        isError: true,
        state: 'failed'
    });

    assertIncludes(html, 'Failed', '3.1 status line reads Failed on error');
    assertIncludes(html, 'permission denied', '3.2 error content rendered inline (not collapsed)');
    // Error state must carry a distinguishable visual class token (red accent).
    assert(html.indexOf('red') !== -1 || html.indexOf('error') !== -1,
        '3.3 error state carries red/error visual class token');
});

await group('4. Empty-content render', () => {
    const empty1 = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_empty',
        toolName: 'noop',
        toolInput: {},
        content: '',
        isError: false,
        state: 'complete'
    });
    assertIncludes(empty1, 'Tool returned no output',
        '4.1 empty-string content shows designed empty-state copy');

    const empty2 = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_empty2',
        toolName: 'noop',
        toolInput: {},
        content: '   \n\t  ',
        isError: false,
        state: 'complete'
    });
    assertIncludes(empty2, 'Tool returned no output',
        '4.2 whitespace-only content shows designed empty-state copy');
});

await group('5. HTML escape safety', () => {
    const malicious = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_xss',
        toolName: '<script>alert(1)</script>',
        toolInput: { x: '<img src=x onerror=alert(1)>' },
        content: '<svg/onload=alert(1)>',
        isError: false,
        state: 'complete'
    });
    assertNotIncludes(malicious, '<script>alert(1)</script>',
        '5.1 raw script tag in tool name is escaped');
    assertNotIncludes(malicious, '<img src=x onerror=alert(1)>',
        '5.2 raw img tag in input is escaped');
    assertNotIncludes(malicious, '<svg/onload=alert(1)>',
        '5.3 raw svg payload in content is escaped');
});

await group('6. mountToolResultCard / resolveToolResultCard correlation', () => {
    _docElements = {};
    const container = mockElement('DIV', 'chat-content-1');

    // Mount a loading card from onToolStart-equivalent
    const loadingCard = ToolResultCardRenderer.mountToolResultCard(container, {
        toolUseId: 'tu_corr_001',
        toolName: 'web_search',
        toolInput: { query: 'hyperrelay' }
    });

    assert(loadingCard !== null, '6.1 mountToolResultCard returns a card element');
    assertEqual(container.children.length, 1, '6.2 card appended once on mount');
    assert(loadingCard.getAttribute('data-tool-use-id') === 'tu_corr_001',
        '6.3 mounted card carries tool_use_id correlation key');

    // Resolve with the matching tool_use_id; expect the SAME card element to be
    // updated in place (no second mount).
    const resolved = ToolResultCardRenderer.resolveToolResultCard(container, {
        toolUseId: 'tu_corr_001',
        content: 'result body',
        isError: false
    });
    assert(resolved !== null, '6.4 resolveToolResultCard finds the loading card and resolves it');
    assertEqual(container.children.length, 1,
        '6.5 resolveToolResultCard does NOT create a second card');
});

await group('7. Multi-card-per-turn isolation', () => {
    _docElements = {};
    const container = mockElement('DIV', 'chat-content-2');

    ToolResultCardRenderer.mountToolResultCard(container, {
        toolUseId: 'tu_a',
        toolName: 'read_file',
        toolInput: { path: '/a' }
    });
    ToolResultCardRenderer.mountToolResultCard(container, {
        toolUseId: 'tu_b',
        toolName: 'read_file',
        toolInput: { path: '/b' }
    });

    assertEqual(container.children.length, 2,
        '7.1 two distinct tool calls produce two distinct cards');

    // Resolve only tu_a; tu_b should remain in loading state.
    ToolResultCardRenderer.resolveToolResultCard(container, {
        toolUseId: 'tu_a',
        content: 'A done',
        isError: false
    });
    assertEqual(container.children.length, 2,
        '7.2 resolving one card does not remove the other');

    // Reviewer-flagged false-positive vector: tu_b (the unresolved sibling) MUST
    // retain its loading state after tu_a is resolved -- otherwise test 7.2 alone
    // would pass even if both cards were inadvertently mutated together.
    let tuBCard = null;
    for (const c of container.children) {
        if (c.getAttribute && c.getAttribute('data-tool-use-id') === 'tu_b') {
            tuBCard = c;
            break;
        }
    }
    assert(tuBCard !== null, '7.3 tu_b card is still present after tu_a resolves');
    assertEqual(tuBCard && tuBCard.getAttribute('data-state'), 'loading',
        '7.4 tu_b retains data-state="loading" after tu_a resolves (no cross-card mutation)');
});

await group('8. ADR-004 quality bar -- structural assertions', () => {
    const html = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_q1',
        toolName: 'read_file',
        toolInput: { path: '/x' },
        content: 'short result',
        isError: false,
        state: 'complete'
    });

    // 8.1 Transition tokens present (smooth state changes)
    assert(html.indexOf('transition') !== -1,
        '8.1 card carries CSS transition tokens (smooth state changes)');

    // 8.2 Hover token present (responsive hover state)
    assert(html.indexOf('hover:') !== -1,
        '8.2 card carries hover: utility tokens (responsive hover state)');

    // 8.3 Loading-state render produces a spinner / pulsing affordance
    const loading = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_load',
        toolName: 'read_file',
        toolInput: { path: '/y' },
        content: '',
        isError: false,
        state: 'loading'
    });
    assert(loading.indexOf('Running') !== -1,
        '8.3 loading state shows Running... status line');
    assert(loading.indexOf('pulse') !== -1 || loading.indexOf('spin') !== -1,
        '8.4 loading state carries spinner/pulse animation token');

    // 8.5 Long content gets a click-to-expand affordance (details/summary or expand class)
    const longContent = 'line\n'.repeat(20);
    const longHtml = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_long',
        toolName: 'read_file',
        toolInput: { path: '/z' },
        content: longContent,
        isError: false,
        state: 'complete'
    });
    assert(longHtml.indexOf('details') !== -1 || longHtml.indexOf('expand') !== -1,
        '8.5 long content has expand affordance (details element or expand class)');
});

await group('9. Truncated key-param value (Wave3a-Ext)', () => {
    // Wave3a-Ext adaptation: the prior test asserted ellipsis truncation via the
    // retired `buildInputSnippet` helper (which JSON-stringified the entire
    // `toolInput` and clipped at 80 chars). That helper is removed in this
    // slice. The replacement contract is `extractKeyParam` + `renderKeyParamRow`,
    // which renders a single tool-specific value (the CMD for bash, the PATH
    // for filesystem tools, etc.) and truncates non-PATH values to 120 chars
    // with an ellipsis suffix. This group preserves the truncation-coverage
    // intent against the new surface.
    const longCommand = 'echo ' + 'x'.repeat(200);
    const html = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_trunc',
        toolName: 'bash',
        toolInput: { command: longCommand },
        content: 'ok',
        isError: false,
        state: 'complete'
    });
    assertIncludes(html, '...', '9.1 long key-param value shows ellipsis truncation');
    assert(longCommand.length > 120,
        '9.2 sanity: long command is well over 120 chars (precondition for truncation test)');
});

await group('10. Body-branch regression -- loading and failed-empty must not borrow success-empty copy', () => {
    // Reviewer CRITICAL #1 (commit 568d23f review): the original branch order had
    // `if (blank)` before `else if (state === 'loading')`, so every loading card
    // (which mounts with content='') rendered the success-empty body alongside
    // the Running... chip.  Same pathology hit failed+blank tools.  These
    // assertions guard the corrected order: loading-first, then blank-with-error
    // (distinct visual), then blank-without-error (success-empty).

    // 10.1 Loading state with empty content MUST NOT render the success-empty body.
    const loadingHtml = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_load_blank',
        toolName: 'read_file',
        toolInput: { path: '/p' },
        content: '',
        isError: false,
        state: 'loading'
    });
    assertNotIncludes(loadingHtml, 'Tool returned no output',
        '10.1 loading state does NOT render the success-empty copy');
    assertNotIncludes(loadingHtml, 'trc-empty"',
        '10.2 loading state does NOT carry the trc-empty class');
    assertNotIncludes(loadingHtml, 'trc-empty-error',
        '10.3 loading state does NOT carry the trc-empty-error class either');
    assertIncludes(loadingHtml, 'Running',
        '10.4 loading state still surfaces the Running... status chip');

    // 10.5-10.8 Failed-state with blank content -- distinct error-tinted empty.
    const failedBlankHtml = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_fail_blank',
        toolName: 'execute_shell',
        toolInput: { cmd: 'noop' },
        content: '',
        isError: true,
        state: 'failed'
    });
    assertIncludes(failedBlankHtml, 'trc-empty-error',
        '10.5 failed-empty render carries the trc-empty-error class');
    assertNotIncludes(failedBlankHtml, 'Tool returned no output',
        '10.6 failed-empty render does NOT borrow the success-empty copy');
    assertIncludes(failedBlankHtml, 'Failed',
        '10.7 failed-empty render keeps the Failed status chip');
    // Visual distinctness from success-empty: error tint (rose) must be present.
    assertIncludes(failedBlankHtml, 'rose',
        '10.8 failed-empty visual treatment carries an error-tinted accent (rose-*)');

    // 10.9 Sanity: success-empty is unchanged for resolved-blank-success cards.
    const successEmptyHtml = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_ok_blank',
        toolName: 'noop',
        toolInput: {},
        content: '',
        isError: false,
        state: 'complete'
    });
    assertIncludes(successEmptyHtml, 'Tool returned no output',
        '10.9 resolved-blank-success still renders the success-empty copy');
    assertNotIncludes(successEmptyHtml, 'trc-empty-error',
        '10.10 resolved-blank-success does NOT carry the error-tinted empty class');
});

await group('11. Wave3a/T3 -- onAgentDone finalize-pass preserves .trc-card nodes', () => {
    // Wave3a/T3 Task 1 regression: the onAgentDone finalize handler in js/app.js
    // wipes bubbleContentEl.innerHTML to re-render full_content, which destroys
    // any ToolResultCard nodes mounted during streaming. The fix mirrors the
    // T1.4 web-search-card pattern: capture .trc-card nodes via cloneNode(true)
    // BEFORE the wipe, then re-append them after the wipe + ws-card / citation
    // reinsertion. This test simulates the preserve-reinsert routine in
    // isolation against the live tool-result-card.js mount path.

    _docElements = {};

    // Inline clone helper: mockElement has no cloneNode shim, so we replicate
    // the subset of cloneNode(true) semantics relevant to this regression --
    // tagName, id, className, innerHTML, _attributes (carries data-tool-use-id
    // and data-state), and recursively cloned children.
    const cloneNodeDeep = (node) => {
        const c = mockElement(node.tagName, node.id);
        c.className = node.className;
        c.innerHTML = node.innerHTML;
        c.textContent = node.textContent;
        c._attributes = Object.assign({}, node._attributes);
        if (node.children && node.children.length) {
            for (const ch of node.children) {
                const cc = cloneNodeDeep(ch);
                cc.parentNode = c;
                c.children.push(cc);
            }
        }
        return c;
    };

    const bubbleContentEl = mockElement('DIV', 'bubble-content-finalize');

    // Mount two real ToolResultCards via the production mount path.
    ToolResultCardRenderer.mountToolResultCard(bubbleContentEl, {
        toolUseId: 'tu_finalize_a',
        toolName: 'read_file',
        toolInput: { path: '/a' }
    });
    ToolResultCardRenderer.mountToolResultCard(bubbleContentEl, {
        toolUseId: 'tu_finalize_b',
        toolName: 'web_search',
        toolInput: { query: 'q' }
    });

    // Resolve one to 'complete' and leave one in 'loading' so we cover state-
    // class preservation across both branches.
    ToolResultCardRenderer.resolveToolResultCard(bubbleContentEl, {
        toolUseId: 'tu_finalize_a',
        content: 'A done',
        isError: false
    });

    // Sanity precondition: both cards exist before the simulated wipe.
    const preCards = bubbleContentEl.querySelectorAll('.trc-card');
    assertEqual(preCards.length, 2,
        '11.1 precondition: two .trc-card nodes mounted before finalize');

    // Simulate the production onAgentDone preserve-reinsert routine using the
    // exact pattern shape now landing in js/app.js: capture, wipe, reinsert.
    const savedTrcCards = Array.from(bubbleContentEl.querySelectorAll('.trc-card'))
        .map(c => cloneNodeDeep(c));
    const originalIds = savedTrcCards.map(c => c.getAttribute('data-tool-use-id'));
    const originalStates = savedTrcCards.map(c => c.getAttribute('data-state'));

    // Wipe (mirrors innerHTML = ... in production).
    bubbleContentEl.children = [];
    bubbleContentEl.innerHTML = '<p>rerendered markdown</p>';

    // Reinsert preserved cards at end of bubble (hotfix ordering: append-after).
    savedTrcCards.forEach(card => {
        bubbleContentEl.appendChild(card);
    });

    // Post-finalize assertions.
    const postCards = bubbleContentEl.querySelectorAll('.trc-card');
    assertEqual(postCards.length, 2,
        '11.2 both .trc-card nodes survive the finalize-pass wipe');

    const postIds = postCards.map(c => c.getAttribute('data-tool-use-id'));
    assert(postIds.indexOf('tu_finalize_a') !== -1,
        '11.3 tu_finalize_a tool_use_id preserved through finalize');
    assert(postIds.indexOf('tu_finalize_b') !== -1,
        '11.4 tu_finalize_b tool_use_id preserved through finalize');
    assertEqual(postIds.join(','), originalIds.join(','),
        '11.5 preserved card document order matches pre-wipe order');

    // State class / data-state preservation across the wipe.
    const postStates = postCards.map(c => c.getAttribute('data-state'));
    assertEqual(postStates.join(','), originalStates.join(','),
        '11.6 data-state attributes preserved (loading vs complete)');

    // The trc-card className token must survive (drives all visual styling).
    assert(postCards[0].className && postCards[0].className.indexOf('trc-card') !== -1,
        '11.7 first preserved card retains .trc-card class token');
    assert(postCards[1].className && postCards[1].className.indexOf('trc-card') !== -1,
        '11.8 second preserved card retains .trc-card class token');
});

await group('12. Wave3a/T3 Task 2 -- onDone finalize-pass preserves .trc-card nodes', () => {
    // Wave3a/T3 Task 2 regression: the onDone handler in js/app.js performs a
    // PHASE 8.2 Virtual DOM Swap that wipes contentDiv.innerHTML across two
    // branches -- (A) finalContentArray + SequentialRenderer, (B) fullText
    // formatAIResponseSafe fallback. Both branches destroy ToolResultCard
    // nodes mounted during streaming. The fix mirrors the Task 1 pattern:
    // capture .trc-card via cloneNode(true) before the wipe block, then
    // re-append after both branches close (before linkifyCitationsInContainer).
    // This test simulates the preserve-reinsert routine in isolation against
    // the live tool-result-card.js mount path.

    _docElements = {};

    // Inline clone helper: mockElement has no cloneNode shim, so we replicate
    // the subset of cloneNode(true) semantics relevant to this regression --
    // tagName, id, className, innerHTML, _attributes (carries data-tool-use-id
    // and data-state), and recursively cloned children.
    const cloneNodeDeep = (node) => {
        const c = mockElement(node.tagName, node.id);
        c.className = node.className;
        c.innerHTML = node.innerHTML;
        c.textContent = node.textContent;
        c._attributes = Object.assign({}, node._attributes);
        if (node.children && node.children.length) {
            for (const ch of node.children) {
                const cc = cloneNodeDeep(ch);
                cc.parentNode = c;
                c.children.push(cc);
            }
        }
        return c;
    };

    const contentDiv = mockElement('DIV', 'bubble-content-ondone');

    // Mount two real ToolResultCards via the production mount path.
    ToolResultCardRenderer.mountToolResultCard(contentDiv, {
        toolUseId: 'tu_done_a',
        toolName: 'read_file',
        toolInput: { path: '/done-a' }
    });
    ToolResultCardRenderer.mountToolResultCard(contentDiv, {
        toolUseId: 'tu_done_b',
        toolName: 'web_search',
        toolInput: { query: 'done-b' }
    });

    // Resolve one to 'complete' and leave one in 'loading' so we cover state-
    // class preservation across both onDone branches.
    ToolResultCardRenderer.resolveToolResultCard(contentDiv, {
        toolUseId: 'tu_done_a',
        content: 'A done',
        isError: false
    });

    // Sanity precondition: both cards exist before the simulated onDone wipe.
    const preCards = contentDiv.querySelectorAll('.trc-card');
    assertEqual(preCards.length, 2,
        '12.1 precondition: two .trc-card nodes mounted before onDone finalize');

    // Simulate the production onDone preserve-reinsert routine using the exact
    // pattern shape landing in js/app.js: capture before the if/else-if wipe,
    // wipe (Branch A or B), reinsert before linkifyCitationsInContainer.
    const savedTrcCards = Array.from(contentDiv.querySelectorAll('.trc-card'))
        .map(c => cloneNodeDeep(c));
    const originalIds = savedTrcCards.map(c => c.getAttribute('data-tool-use-id'));
    const originalStates = savedTrcCards.map(c => c.getAttribute('data-state'));

    // Wipe (mirrors contentDiv.innerHTML = finalHtml or formatAIResponseSafe).
    contentDiv.children = [];
    contentDiv.innerHTML = '<p>onDone rerendered final markdown</p>';

    // Reinsert preserved cards at end of contentDiv (hotfix ordering: append-after).
    savedTrcCards.forEach(card => {
        contentDiv.appendChild(card);
    });

    // Post-finalize assertions.
    const postCards = contentDiv.querySelectorAll('.trc-card');
    assertEqual(postCards.length, 2,
        '12.2 both .trc-card nodes survive the onDone virtual DOM swap wipe');

    const postIds = postCards.map(c => c.getAttribute('data-tool-use-id'));
    assert(postIds.indexOf('tu_done_a') !== -1,
        '12.3 tu_done_a tool_use_id preserved through onDone finalize');
    assert(postIds.indexOf('tu_done_b') !== -1,
        '12.4 tu_done_b tool_use_id preserved through onDone finalize');
    assertEqual(postIds.join(','), originalIds.join(','),
        '12.5 preserved card document order matches pre-wipe order');

    // State class / data-state preservation across the wipe.
    const postStates = postCards.map(c => c.getAttribute('data-state'));
    assertEqual(postStates.join(','), originalStates.join(','),
        '12.6 data-state attributes preserved (loading vs complete)');

    // The trc-card className token must survive (drives all visual styling).
    assert(postCards[0].className && postCards[0].className.indexOf('trc-card') !== -1,
        '12.7 first preserved card retains .trc-card class token');
    assert(postCards[1].className && postCards[1].className.indexOf('trc-card') !== -1,
        '12.8 second preserved card retains .trc-card class token');
});

await group('13. Tool-specific param extraction', () => {
    // Wave3a-Ext: the new `extractKeyParam` helper resolves a single
    // human-relevant parameter from `toolInput` per a tool-name lookup table
    // (PATH for filesystem tools, CMD for shell tools, PATTERN for grep,
    // etc.). The helper returns `{ label, value }` for mapped tools with a
    // resolvable string value, or `null` otherwise. The `renderKeyParamRow`
    // companion turns the tuple into a Tailwind-styled param chip; null
    // renders nothing (no JSON-dump fallback). This group pins both the
    // extraction table contract and the integrated render output.
    //
    // `extractKeyParam` is a module-private helper (not exported on
    // window.ToolResultCardRenderer). The eval'd module source above
    // declares it at the top level of this test file's scope, so direct
    // identifier reference resolves through the surrounding lexical scope.

    // 13.1 file_write -> PATH from toolInput.path
    const r1 = extractKeyParam('file_write', { path: 'test4.txt', content: '...' });
    assert(r1 && r1.label === 'PATH' && r1.value === 'test4.txt',
        '13.1 file_write returns {label: PATH, value: test4.txt}');

    // 13.2 file_read -> PATH from toolInput.path (absolute path)
    const r2 = extractKeyParam('file_read', { path: '/abs/path/file.py' });
    assert(r2 && r2.label === 'PATH' && r2.value === '/abs/path/file.py',
        '13.2 file_read returns {label: PATH, value: /abs/path/file.py}');

    // 13.3 bash -> CMD from toolInput.command
    const r3 = extractKeyParam('bash', { command: 'ls -la' });
    assert(r3 && r3.label === 'CMD' && r3.value === 'ls -la',
        '13.3 bash returns {label: CMD, value: ls -la}');

    // 13.4 grep -> PATTERN from toolInput.pattern
    const r4 = extractKeyParam('grep', { pattern: 'TODO:' });
    assert(r4 && r4.label === 'PATTERN' && r4.value === 'TODO:',
        '13.4 grep returns {label: PATTERN, value: TODO:}');

    // 13.5 unmapped tool -> null
    const r5 = extractKeyParam('think', { thought: 'whatever' });
    assertEqual(r5, null,
        '13.5 unmapped tool name returns null (no param row renders)');

    // 13.6 mapped tool with missing value -> null
    const r6 = extractKeyParam('file_write', { content: 'no path' });
    assertEqual(r6, null,
        '13.6 mapped tool with missing value field returns null');

    // 13.7 integrated render: file_write with path surfaces the basename
    // AND the retired `$ {` JSON-dump prefix is absent. Single assertion
    // tests both invariants (the dispatch enumerates this as one case).
    const html = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_kp_render',
        toolName: 'file_write',
        toolInput: { path: 'app.js', content: '// ...' },
        content: 'wrote app.js',
        isError: false,
        state: 'complete'
    });
    assert(html.indexOf('app.js') !== -1 && html.indexOf('$ {') === -1,
        '13.7 file_write render surfaces app.js AND omits the retired $ { JSON-dump prefix');
});

await group('14. Hotfix-1: param row persists through mount->resolve when payload omits toolInput', () => {
    // Regression for Hotfix-1 (2026-05-02): production callers (app.js
    // onToolResult and pollHistory remount) invoke resolveToolResultCard with
    // only {toolUseId, content, isError} -- they do NOT re-supply toolName or
    // toolInput. Without the mount-time stash recovery, extractKeyParam runs
    // against null and the param row disappears the moment the card resolves
    // from loading -> complete/failed. This group pins the recovery path so
    // the chip survives the transition end-to-end.
    _docElements = {};
    const container = mockElement('DIV', 'chat-content-hotfix1');

    // Mount with full toolInput (matches app.js onToolStart shape).
    ToolResultCardRenderer.mountToolResultCard(container, {
        toolUseId: 'tu_hf1_edit',
        toolName: 'file_edit',
        toolInput: { path: 'test3.txt', old_str: 'a', new_str: 'b' }
    });

    // Resolve with the truncated payload that production app.js actually
    // sends (no toolName, no toolInput). The chip MUST survive.
    ToolResultCardRenderer.resolveToolResultCard(container, {
        toolUseId: 'tu_hf1_edit',
        content: "edit blocked: 'test3.txt' has not been read in this session.",
        isError: true
    });

    const resolvedCard = container.children[container.children.length - 1];
    assert(resolvedCard && resolvedCard.getAttribute('data-state') === 'failed',
        '14.1 resolved card carries data-state=failed for is_error payload');
    assert(resolvedCard && resolvedCard.innerHTML.indexOf('test3.txt') !== -1,
        '14.2 resolved card param row still surfaces the original PATH value (test3.txt)');
    assert(resolvedCard && resolvedCard.innerHTML.indexOf('PATH') !== -1,
        '14.3 resolved card param row still carries the PATH label chip');

    // Stash propagation: a SECOND resolve on the same toolUseId (pollHistory
    // re-render scenario) must keep the chip even when the truncated payload
    // is re-applied to the now-resolved card.
    ToolResultCardRenderer.resolveToolResultCard(container, {
        toolUseId: 'tu_hf1_edit',
        content: "edit blocked: 'test3.txt' has not been read in this session.",
        isError: true
    });
    const reResolvedCard = container.children[container.children.length - 1];
    assert(reResolvedCard && reResolvedCard.innerHTML.indexOf('test3.txt') !== -1,
        '14.4 re-resolved card retains PATH value via stash propagation');
});

await group('15. Wave3e -- web-search rich result card sub-component', () => {
    // Wave3e Task 4: a tool-name-aware body branch in renderToolResultCardHtml
    // delegates to a new sub-component (window.WebSearchResultCardRenderer)
    // when the tool name is `web_search` AND the content parses as a
    // WebSearchResult envelope. The sub-component lives at
    // js/components/web-search-result-card.js. Class names use the
    // disambiguating root .web-search-result-card to avoid collision with
    // the Stable-engine .web-search-card / .web-search-citations DOM artifacts.
    //
    // The sub-component is loaded into the test process via the same eval
    // pattern as the host renderer: read the file, strip ES exports, eval.
    // Both `canRender` and `renderHtml` are pure functions exported on
    // window.WebSearchResultCardRenderer.

    // Load the sub-component into this test process.
    const subPath = path.join(__dirname, '..', 'js', 'components', 'web-search-result-card.js');
    if (!fs.existsSync(subPath)) {
        // Tests authored ahead of implementation -- record a clear FAIL so
        // the TDD red signal is unambiguous; do not abort the suite.
        assert(false, '15.0 sub-component file js/components/web-search-result-card.js exists');
        return;
    }
    const subSrc = fs.readFileSync(subPath, 'utf-8');
    let subCjs = subSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
    subCjs = subCjs.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
    eval(subCjs);
    const Renderer = global.window.WebSearchResultCardRenderer;

    assert(Renderer && typeof Renderer.canRender === 'function'
        && typeof Renderer.renderHtml === 'function',
        '15.1 window.WebSearchResultCardRenderer exposes canRender + renderHtml');

    // ---- canRender contract -----------------------------------------------

    // 15.2 well-formed JSON with all required envelope fields -> true
    const validEnvelope = JSON.stringify({
        query: 'hyperrelay vs cursor',
        answer: 'Both are AI IDEs.',
        sources: [
            { url: 'https://example.com/a', title: 'A', snippet: 'sa' }
        ],
        provider: 'gemini',
        model_id: 'gemini-2.5-pro'
    });
    assert(Renderer.canRender(validEnvelope) === true,
        '15.2 canRender returns true for well-formed envelope JSON');

    // 15.3 malformed JSON -> false
    assert(Renderer.canRender('{not valid json') === false,
        '15.3 canRender returns false for malformed JSON');

    // 15.4 non-object payload (e.g., a JSON string) -> false
    assert(Renderer.canRender(JSON.stringify('just a string')) === false,
        '15.4 canRender returns false for non-object JSON payload');

    // 15.5 missing required field (no query) -> false
    const missingQuery = JSON.stringify({
        sources: [{ url: 'u', title: 't', snippet: 's' }],
        provider: 'gemini'
    });
    assert(Renderer.canRender(missingQuery) === false,
        '15.5 canRender returns false when required field `query` is missing');

    // ---- renderHtml -- 3 sources baseline ---------------------------------

    const threeSources = JSON.stringify({
        query: 'best ide 2026',
        answer: 'Multiple options compete.',
        sources: [
            { url: 'https://alpha.example.com/path', title: 'Alpha Article', snippet: 'alpha snippet body', favicon_url: 'https://alpha.example.com/favicon.ico' },
            { url: 'https://beta.example.org/page', title: 'Beta Page', snippet: 'beta snippet body' },
            { url: 'https://gamma.example.net/post', title: 'Gamma Post', snippet: 'gamma snippet body' }
        ],
        provider: 'openai',
        model_id: 'gpt-5'
    });
    const threeHtml = Renderer.renderHtml(threeSources);
    // 15.6 contains all three URLs
    assert(threeHtml.indexOf('https://alpha.example.com/path') !== -1
        && threeHtml.indexOf('https://beta.example.org/page') !== -1
        && threeHtml.indexOf('https://gamma.example.net/post') !== -1,
        '15.6 renderHtml output contains all three source URLs');
    // 15.7 contains all three titles + provider chip
    assert(threeHtml.indexOf('Alpha Article') !== -1
        && threeHtml.indexOf('Beta Page') !== -1
        && threeHtml.indexOf('Gamma Post') !== -1
        && threeHtml.toLowerCase().indexOf('openai') !== -1,
        '15.7 renderHtml output contains all three titles and provider attribution');

    // ---- renderHtml -- empty sources + non-blank answer -------------------

    const answerOnly = JSON.stringify({
        query: 'concept question',
        answer: 'Synthesized answer body.',
        sources: [],
        provider: 'anthropic'
    });
    const answerHtml = Renderer.renderHtml(answerOnly);
    assert(answerHtml.indexOf('Synthesized answer body.') !== -1,
        '15.8 empty sources + non-blank answer renders the answer block');

    // ---- renderHtml -- empty sources AND blank answer -> empty state ------

    const trulyEmpty = JSON.stringify({
        query: 'no results query',
        answer: '',
        sources: [],
        provider: 'deepseek'
    });
    const emptyHtml = Renderer.renderHtml(trulyEmpty);
    assert(emptyHtml.toLowerCase().indexOf('no results') !== -1,
        '15.9 empty sources AND blank answer surfaces designed empty-state copy');

    // ---- renderHtml -- graceful degradation on missing optional fields ----

    const noFavicon = JSON.stringify({
        query: 'q',
        answer: null,
        sources: [{ url: 'https://nofavicon.test/p', title: 'NoFavTitle', snippet: 'snip' }],
        provider: 'xai'
    });
    let degradeHtml = '';
    let degradeError = null;
    try {
        degradeHtml = Renderer.renderHtml(noFavicon);
    } catch (e) {
        degradeError = e;
    }
    assert(degradeError === null && degradeHtml.indexOf('NoFavTitle') !== -1,
        '15.10 source missing optional favicon_url renders without error');

    // ---- TRC integration -- toolName=web_search routes to rich card -------

    const richIntegrationHtml = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_wsr_001',
        toolName: 'web_search',
        toolInput: { query: 'q' },
        content: threeSources,
        isError: false,
        state: 'complete'
    });
    assertIncludes(richIntegrationHtml, 'web-search-result-card',
        '15.11 TRC integration with toolName=web_search delegates to rich card root class');
    assertNotIncludes(richIntegrationHtml, 'Tool returned no output',
        '15.12 TRC integration with valid web_search payload does NOT render the success-empty fallback body');

    // ---- TRC integration -- malformed content falls through to text body --

    const fallthroughHtml = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_wsr_002',
        toolName: 'web_search',
        toolInput: { query: 'q' },
        content: '{not parseable}',
        isError: false,
        state: 'complete'
    });
    assertNotIncludes(fallthroughHtml, 'web-search-result-card',
        '15.13 TRC integration with malformed web_search content falls through (rich card NOT rendered)');
});

// === Group 16. File diff card integration ===
await group('16. Wave3d-alpha -- file diff card body branch integration', () => {
    // Wave 3d-alpha Task 4: extend the toolName-aware body branch in
    // renderToolResultCardHtml to detect file_edit / file_write tool results
    // carrying a parseable diff envelope and delegate the body slot to a
    // separately-loaded sub-component (window.FileDiffCardRenderer). The
    // sub-component lives at js/components/file-diff-card.js and exposes
    // canRender + renderHtml as pure functions (architectural mirror of the
    // Wave 3e WebSearchResultCardRenderer pattern).
    //
    // The sub-component is loaded into the test process via the same eval
    // pattern as the host renderer and the Wave 3e sub-component: read the
    // file, strip ES exports, eval. After load, both `canRender` and
    // `renderHtml` are reachable on window.FileDiffCardRenderer.

    const subPath = path.join(__dirname, '..', 'js', 'components', 'file-diff-card.js');
    if (!fs.existsSync(subPath)) {
        assert(false, '16.0 sub-component file js/components/file-diff-card.js exists');
        return;
    }
    loadFdcWithSiblings();
    const DiffRenderer = global.window.FileDiffCardRenderer;
    if (!DiffRenderer || typeof DiffRenderer.canRender !== 'function'
        || typeof DiffRenderer.renderHtml !== 'function') {
        // Surface-load failure -- record a single FAIL to surface the cause and
        // bail before the rest of the group dereferences a missing renderer.
        assert(false, '16.surface window.FileDiffCardRenderer must expose canRender + renderHtml');
        return;
    }

    // ---- Fixture builders -------------------------------------------------

    const wellFormedEdit = JSON.stringify({
        summary: "staged edit to 'demo.txt' (1 occurrence queued)",
        diff: {
            path: 'demo.txt',
            operation: 'edit',
            lines: [
                { kind: 'hunk_header', old_lineno: null, new_lineno: null, text: '@@ -1,2 +1,2 @@' },
                { kind: 'context',  old_lineno: 1, new_lineno: 1, text: 'hello' },
                { kind: 'deletion', old_lineno: 2, new_lineno: null, text: 'world' },
                { kind: 'addition', old_lineno: null, new_lineno: 2, text: 'there' }
            ],
            old_line_count: 2,
            new_line_count: 2,
            is_create: false
        }
    });

    const createEnvelope = JSON.stringify({
        summary: "wrote new file 'fresh.md' (3 lines)",
        diff: {
            path: 'fresh.md',
            operation: 'write',
            lines: [
                { kind: 'addition', old_lineno: null, new_lineno: 1, text: 'first line' },
                { kind: 'addition', old_lineno: null, new_lineno: 2, text: 'second line' },
                { kind: 'addition', old_lineno: null, new_lineno: 3, text: 'third line' }
            ],
            old_line_count: 0,
            new_line_count: 3,
            is_create: true
        }
    });

    const longLines = [];
    longLines.push({ kind: 'hunk_header', old_lineno: null, new_lineno: null, text: '@@ -1,15 +1,15 @@' });
    for (let i = 1; i <= 15; i++) {
        longLines.push({ kind: 'addition', old_lineno: null, new_lineno: i, text: 'added line ' + i });
    }
    const longEnvelope = JSON.stringify({
        summary: "wrote 'big.txt' (15 lines)",
        diff: {
            path: 'big.txt',
            operation: 'write',
            lines: longLines,
            old_line_count: 0,
            new_line_count: 15,
            is_create: true
        }
    });

    const emptyLinesEnvelope = JSON.stringify({
        summary: "no-op edit on 'still.txt' (0 occurrences)",
        diff: {
            path: 'still.txt',
            operation: 'edit',
            lines: [],
            old_line_count: 4,
            new_line_count: 4,
            is_create: false
        }
    });

    const nullDiffFailure = JSON.stringify({
        summary: "edit blocked: old_str not found in 'demo.txt'",
        diff: null
    });

    const webSearchShape = JSON.stringify({
        query: 'irrelevant', answer: 'no diff here',
        sources: [], provider: 'gemini'
    });

    // ---- 16.1 canRender well-formed envelope -> true ---------------------
    assert(DiffRenderer.canRender(wellFormedEdit) === true,
        '16.1 canRender returns true for a well-formed file_edit diff envelope');

    // ---- 16.2 canRender malformed JSON -> false --------------------------
    assert(DiffRenderer.canRender('{not parseable diff}') === false,
        '16.2 canRender returns false for malformed JSON');

    // ---- 16.3 canRender envelope with null diff -> false -----------------
    assert(DiffRenderer.canRender(nullDiffFailure) === false,
        '16.3 canRender returns false for envelope with diff: null (failed-edit shape)');

    // ---- 16.4 canRender non-file-edit payload (web_search shape) -> false
    assert(DiffRenderer.canRender(webSearchShape) === false,
        '16.4 canRender returns false for a web_search-shaped envelope (no diff field)');

    // ---- 16.5 renderHtml simple edit shows addition + deletion lines -----
    const simpleHtml = DiffRenderer.renderHtml(wellFormedEdit);
    assert(simpleHtml.indexOf('fdc-line--add') !== -1
        && simpleHtml.indexOf('fdc-line--del') !== -1,
        '16.5 renderHtml simple edit output contains addition AND deletion line classes');

    // ---- 16.6 renderHtml create shows is_create treatment ----------------
    const createHtml = DiffRenderer.renderHtml(createEnvelope);
    assert(createHtml.indexOf('fdc-chip--create') !== -1
        && createHtml.indexOf('fdc-body--is-create') !== -1,
        '16.6 renderHtml create envelope shows CREATE chip + is-create body modifier');

    // ---- 16.7 renderHtml long diff collapses with details affordance -----
    const longHtml = DiffRenderer.renderHtml(longEnvelope);
    assert(longHtml.indexOf('<details') !== -1
        && (longHtml.indexOf('Show full diff') !== -1
            || longHtml.indexOf('more lines') !== -1),
        '16.7 renderHtml long diff (>12 lines) produces a <details> with collapse affordance copy');

    // ---- 16.8 renderHtml empty lines shows empty state -------------------
    const emptyHtml = DiffRenderer.renderHtml(emptyLinesEnvelope);
    assert(emptyHtml.indexOf('fdc-empty') !== -1
        && emptyHtml.indexOf('No changes produced') !== -1,
        '16.8 renderHtml empty-lines envelope renders the designed empty state');

    // ---- 16.9 TRC integration: file_edit + complete + valid envelope -----
    // Bright-line test per Worker Escalation Calibration: the LA's smoke-test
    // path. Output MUST contain the rich diff card markup AND must NOT
    // surface the default text-body "trc-output" plain-content branch as the
    // body slot (the rich card replaces the text body entirely).
    const trcRichHtml = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_fd_001',
        toolName: 'file_edit',
        toolInput: { path: 'demo.txt', old_str: 'world', new_str: 'there' },
        content: wellFormedEdit,
        isError: false,
        state: 'complete'
    });
    assert(trcRichHtml.indexOf('file-diff-card') !== -1
        && trcRichHtml.indexOf('fdc-line--add') !== -1
        && trcRichHtml.indexOf('Tool returned no output') === -1,
        '16.9 TRC integration with toolName=file_edit + valid envelope renders the rich diff card markup AND suppresses the default empty-fallback body');

    // ---- 16.10 TRC integration: file_edit + failed + null diff -----------
    // The canRender gate on null diff returns false, so the rich-card branch
    // declines and the existing failed-state text-body branch handles the
    // summary instead. Verifies the fall-through path stays clean.
    const trcFailHtml = ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu_fd_002',
        toolName: 'file_edit',
        toolInput: { path: 'demo.txt', old_str: 'missing', new_str: 'x' },
        content: nullDiffFailure,
        isError: true,
        state: 'failed'
    });
    assert(trcFailHtml.indexOf('file-diff-card') === -1
        && trcFailHtml.indexOf('trc-output-error') !== -1,
        '16.10 TRC integration with failed file_edit (diff: null) suppresses the rich card AND falls through to the existing inline-error text body');
});

// === Group 17. Wave3d-beta-i Task 4 -- file-diff-card revert affordance ===
await group('17. Wave3d-beta-i Task 4 -- file-diff-card revert affordance', async () => {
    // Wave 3d-beta-i Task 4 populates the reserved footer slot in
    // js/components/file-diff-card.js with: (a) a Revert button that gates
    // behind an inline confirmation surface (NOT a modal -- §11 forbids it);
    // (b) the kind-switch response handlers covering the six T3 kinds plus
    // the network-failure fallthrough; (c) the muted reverted-state visual
    // applied to the card root via the data-fdc-state attribute. The
    // renderer accepts an optional second argument carrying { state } so
    // it can suppress the revert button for failed-state envelopes without
    // requiring TRC modification (TRC's existing 1-arg call defaults to
    // state='complete', preserving production behavior).
    //
    // For dynamic interactions, the module exposes a synchronous helper
    // window.FileDiffCardRenderer.applyRevertAction(rootEl, action, options)
    // so this test harness can drive the state machine with synthetic DOM
    // and a mock fetch:
    //   - 'show-confirm' -- transitions footer from default to confirmation surface.
    //   - 'cancel'       -- restores default revert button.
    //   - 'commit'       -- async; POSTs to /api/engine-rebuild/revert/last.
    //                       options.fetch overrides the fetch implementation;
    //                       options.sessionId overrides window.activeAgenticSessionId.
    //   - 'response'     -- applies a mock response payload to the kind-switch
    //                       (used by tests so they don't have to await the
    //                       network through the mock fetch resolver).
    //   - 'dismiss-block', 'retry' -- secondary surfaces for OOB block + error.

    loadFdcWithSiblings();
    const DiffRenderer = global.window.FileDiffCardRenderer;
    if (!DiffRenderer
        || typeof DiffRenderer.canRender !== 'function'
        || typeof DiffRenderer.renderHtml !== 'function'
        || typeof DiffRenderer.applyRevertAction !== 'function') {
        assert(false, '17.surface FileDiffCardRenderer must expose canRender + renderHtml + applyRevertAction');
        return;
    }

    // ---- Fixtures ---------------------------------------------------------
    const completeEditEnvelope = JSON.stringify({
        summary: "edit applied to 'test3.txt'",
        diff: {
            path: 'workspace/notes/test3.txt',
            operation: 'edit',
            lines: [
                { kind: 'context', old_lineno: 1, new_lineno: 1, text: 'alpha' },
                { kind: 'deletion', old_lineno: 2, new_lineno: null, text: 'beta' },
                { kind: 'addition', old_lineno: null, new_lineno: 2, text: 'gamma' }
            ],
            old_line_count: 2,
            new_line_count: 2,
            is_create: false
        }
    });

    const failedEditEnvelope = JSON.stringify({
        summary: "edit attempted on 'broken.txt'",
        diff: {
            path: 'broken.txt',
            operation: 'edit',
            lines: [
                { kind: 'context', old_lineno: 1, new_lineno: 1, text: 'unchanged' }
            ],
            old_line_count: 1,
            new_line_count: 1,
            is_create: false
        }
    });

    const webSearchShape = JSON.stringify({
        query: 'irrelevant', answer: 'no diff here',
        sources: [], provider: 'gemini'
    });

    // Slice cardHtml to extract the substring carrying the footer slot's
    // inner content (depth-aware so nested confirmation/error surfaces
    // close cleanly). Used by tests that don't need a full DOM tree.
    const extractFooterHtml = (cardHtml) => {
        const slotIdx = cardHtml.indexOf('data-fdc-slot="revert"');
        if (slotIdx === -1) return '';
        const openEnd = cardHtml.indexOf('>', slotIdx);
        if (openEnd === -1) return '';
        let depth = 1;
        let i = openEnd + 1;
        while (i < cardHtml.length && depth > 0) {
            const nextOpen = cardHtml.indexOf('<div', i);
            const nextClose = cardHtml.indexOf('</div>', i);
            if (nextClose === -1) break;
            if (nextOpen !== -1 && nextOpen < nextClose) {
                depth += 1;
                i = nextOpen + 4;
            } else {
                depth -= 1;
                if (depth === 0) {
                    return cardHtml.slice(openEnd + 1, nextClose);
                }
                i = nextClose + 6;
            }
        }
        return cardHtml.slice(openEnd + 1);
    };

    // Build a mock card-root element holding the rendered footer slot,
    // exposing it via querySelector('.fdc-footer'). The shim's
    // querySelector walks immediate children for a class match.
    const buildCardRoot = (html) => {
        const wrap = mockElement('DIV', '');
        wrap.className = 'file-diff-card fdc-root';
        wrap.innerHTML = html;
        // Lift the root-level data attributes that applyRevertAction reads
        // (data-fdc-path, data-fdc-operation-label) up onto the wrap so
        // the renderer's getAttribute calls resolve correctly. The shim
        // does not parse innerHTML into actual child attributes; we do
        // it explicitly here.
        const pathMatch = html.match(/<div class="file-diff-card[^"]*"[^>]*data-fdc-path="([^"]*)"/);
        if (pathMatch) wrap.setAttribute('data-fdc-path', pathMatch[1]);
        const opMatch = html.match(/<div class="file-diff-card[^"]*"[^>]*data-fdc-operation-label="([^"]*)"/);
        if (opMatch) wrap.setAttribute('data-fdc-operation-label', opMatch[1]);
        const footer = mockElement('DIV', '');
        footer.className = 'fdc-footer';
        footer.setAttribute('data-fdc-slot', 'revert');
        footer.innerHTML = extractFooterHtml(html);
        wrap.appendChild(footer);
        const stateMatch = html.match(/data-fdc-state="([^"]+)"/);
        if (stateMatch) wrap.setAttribute('data-fdc-state', stateMatch[1]);
        return wrap;
    };

    // ---- 17.1 revert button renders for file_edit complete envelope ----
    const completeHtml = DiffRenderer.renderHtml(completeEditEnvelope, { state: 'complete' });
    const footerHtml1 = extractFooterHtml(completeHtml);
    assert(footerHtml1.indexOf('fdc-revert-btn') !== -1
        && footerHtml1.indexOf('Revert') !== -1,
        '17.1 revert button renders for file_edit complete envelope');

    // ---- 17.2 revert button does NOT render for failed-state envelope --
    const failedHtml = DiffRenderer.renderHtml(failedEditEnvelope, { state: 'failed' });
    const footerHtml2 = extractFooterHtml(failedHtml);
    assert(footerHtml2.indexOf('fdc-revert-btn') === -1,
        '17.2 revert button does not render for failed-state envelope');

    // ---- 17.3 non-file envelope (web_search shape) does not pass canRender
    assert(DiffRenderer.canRender(webSearchShape) === false,
        '17.3 non-file envelope does not pass canRender; no diff card rendered (revert button never reached)');

    // ---- 17.4 click revert -> confirmation surface ---------------------
    const root4 = buildCardRoot(completeHtml);
    DiffRenderer.applyRevertAction(root4, 'show-confirm');
    const footer4 = root4.querySelector('.fdc-footer');
    assert(footer4.innerHTML.indexOf('Revert edit to') !== -1
        && footer4.innerHTML.indexOf('test3.txt') !== -1
        && footer4.innerHTML.indexOf('Yes, revert') !== -1
        && footer4.innerHTML.indexOf('Cancel') !== -1,
        '17.4 click revert transitions footer to confirmation surface with operation + basename + Yes/Cancel');

    // ---- 17.5 click cancel -> restores default revert button -----------
    DiffRenderer.applyRevertAction(root4, 'cancel');
    const footer5 = root4.querySelector('.fdc-footer');
    assert(footer5.innerHTML.indexOf('fdc-revert-btn') !== -1
        && footer5.innerHTML.indexOf('Yes, revert') === -1,
        '17.5 click cancel restores default revert button');

    // ---- 17.6 yes-revert fires POST with correct URL + body ------------
    const root6 = buildCardRoot(completeHtml);
    let capturedUrl = null;
    let capturedOptions = null;
    const mockFetch6 = async (url, options) => {
        capturedUrl = url;
        capturedOptions = options;
        return {
            ok: true,
            status: 200,
            json: async () => ({ ok: true, reverted: true, kind: 'reverted', edit_id: 'e1' })
        };
    };
    DiffRenderer.applyRevertAction(root6, 'show-confirm');
    await DiffRenderer.applyRevertAction(root6, 'commit', {
        fetch: mockFetch6,
        sessionId: 'sess_abc'
    });
    assert(capturedUrl === '/api/engine-rebuild/revert/last',
        '17.6a yes-revert POSTs to /api/engine-rebuild/revert/last');
    const body6 = capturedOptions ? JSON.parse(capturedOptions.body) : {};
    assert(body6.session_id === 'sess_abc'
        && body6.path === 'workspace/notes/test3.txt',
        '17.6b POST body carries session_id + path matching the envelope');

    // ---- 17.7 reverted response -> muted reverted-state visual ---------
    const root7 = buildCardRoot(completeHtml);
    DiffRenderer.applyRevertAction(root7, 'show-confirm');
    DiffRenderer.applyRevertAction(root7, 'response', {
        response: { ok: true, reverted: true, kind: 'reverted', edit_id: 'e2' }
    });
    const footer7 = root7.querySelector('.fdc-footer');
    assert(root7.getAttribute('data-fdc-state') === 'reverted'
        && (footer7.innerHTML === '' || footer7.innerHTML.trim() === ''),
        '17.7 reverted response sets data-fdc-state="reverted" on root + clears footer slot');

    // ---- 17.8 no_history response -> "Already reverted" inline copy ----
    const root8 = buildCardRoot(completeHtml);
    DiffRenderer.applyRevertAction(root8, 'show-confirm');
    DiffRenderer.applyRevertAction(root8, 'response', {
        response: { ok: true, reverted: false, kind: 'no_history' }
    });
    const footer8 = root8.querySelector('.fdc-footer');
    assert(footer8.innerHTML.indexOf('Already reverted') !== -1
        && footer8.innerHTML.indexOf('fdc-revert-no-history') !== -1,
        '17.8 no_history response shows muted "Already reverted" inline copy');

    // ---- 17.9 hash_mismatch -> out-of-band block UI --------------------
    const root9 = buildCardRoot(completeHtml);
    DiffRenderer.applyRevertAction(root9, 'show-confirm');
    DiffRenderer.applyRevertAction(root9, 'response', {
        response: {
            ok: false,
            reverted: false,
            kind: 'hash_mismatch',
            error: 'File modified externally since the edit was recorded; revert refused to avoid overwriting out-of-band changes.'
        }
    });
    const footer9 = root9.querySelector('.fdc-footer');
    assert(footer9.innerHTML.indexOf('Revert blocked') !== -1
        && footer9.innerHTML.indexOf('test3.txt') !== -1
        && footer9.innerHTML.indexOf('modified outside this chat') !== -1
        && footer9.innerHTML.indexOf('overwrite those changes') !== -1
        && footer9.innerHTML.indexOf('Dismiss') !== -1
        && footer9.innerHTML.indexOf('fdc-revert-block') !== -1,
        '17.9 hash_mismatch shows OOB block UI with "Revert blocked" heading + basename + frozen copy + Dismiss');

    // ---- 17.10 file_missing -> "File no longer exists" inline copy -----
    const root10 = buildCardRoot(completeHtml);
    DiffRenderer.applyRevertAction(root10, 'show-confirm');
    DiffRenderer.applyRevertAction(root10, 'response', {
        response: {
            ok: false,
            reverted: false,
            kind: 'file_missing',
            error: 'The target file no longer exists on disk.'
        }
    });
    const footer10 = root10.querySelector('.fdc-footer');
    assert(footer10.innerHTML.indexOf('File no longer exists') !== -1,
        '17.10 file_missing response shows "File no longer exists" inline copy');

    // ---- 17.11 internal -> error tone + Retry button -------------------
    const root11 = buildCardRoot(completeHtml);
    DiffRenderer.applyRevertAction(root11, 'show-confirm');
    DiffRenderer.applyRevertAction(root11, 'response', {
        response: {
            ok: false,
            reverted: false,
            kind: 'internal',
            error: 'Internal server error: RuntimeError'
        }
    });
    const footer11 = root11.querySelector('.fdc-footer');
    assert(footer11.innerHTML.indexOf('fdc-revert-error') !== -1
        && footer11.innerHTML.indexOf('Retry') !== -1
        && footer11.innerHTML.indexOf('Internal server error') !== -1,
        '17.11 internal error response shows error tone + Retry button + server error text');

    // ---- 17.12 prefers-reduced-motion: rendered surfaces carry the contract hint
    const origMatchMedia = global.window.matchMedia;
    global.window.matchMedia = (q) => ({
        matches: String(q).indexOf('reduce') !== -1,
        addEventListener() {}, removeEventListener() {}
    });
    try {
        const root12 = buildCardRoot(completeHtml);
        DiffRenderer.applyRevertAction(root12, 'show-confirm');
        const footer12 = root12.querySelector('.fdc-footer');
        assert(footer12.innerHTML.indexOf('fdc-revert--reduced-motion') !== -1
            || footer12.innerHTML.indexOf('data-reduced-motion="true"') !== -1,
            '17.12 prefers-reduced-motion: confirmation surface carries the reduced-motion contract hint');
    } finally {
        global.window.matchMedia = origMatchMedia;
    }

    // ---- Hotfix-6: fdcGetSessionId fallback chain -------------------------
    // Shared mock fetch for session-id fallback tests.
    const makeSessionCaptureFetch = () => {
        let capturedBody = null;
        const fn = async (_url, opts) => {
            capturedBody = JSON.parse(opts.body);
            return { ok: true, status: 200, json: async () => ({ ok: true, reverted: true, kind: 'reverted', edit_id: 'hf6' }) };
        };
        fn.getBody = () => capturedBody;
        return fn;
    };

    // ---- 17.13 options.sessionId takes highest priority ------------------
    {
        const savedWin = global.window.activeAgenticSessionId;
        global.window.activeAgenticSessionId = 'window-id-13';
        try {
            const root13 = buildCardRoot(completeHtml);
            DiffRenderer.applyRevertAction(root13, 'show-confirm');
            const f13 = makeSessionCaptureFetch();
            await DiffRenderer.applyRevertAction(root13, 'commit', { fetch: f13, sessionId: 'opt-id-13' });
            assert(f13.getBody() !== null && f13.getBody().session_id === 'opt-id-13',
                '17.13 options.sessionId takes highest priority over window.activeAgenticSessionId');
        } finally {
            global.window.activeAgenticSessionId = savedWin;
        }
    }

    // ---- 17.16 returns '' when all sources absent -----------------------
    {
        const savedWin = global.window.activeAgenticSessionId;
        const savedLs = global.window.localStorage;
        global.window.activeAgenticSessionId = undefined;
        global.window.localStorage = { getItem: () => null };
        try {
            const root16 = buildCardRoot(completeHtml);
            DiffRenderer.applyRevertAction(root16, 'show-confirm');
            const f16 = makeSessionCaptureFetch();
            await DiffRenderer.applyRevertAction(root16, 'commit', { fetch: f16 });
            assert(f16.getBody() !== null && f16.getBody().session_id === '',
                '17.16 returns empty string when options, window.activeAgenticSessionId, and localStorage all absent');
        } finally {
            global.window.activeAgenticSessionId = savedWin;
            global.window.localStorage = savedLs;
        }
    }

    // ---- 17.17 localStorage.getItem throws (private-mode); no crash -----
    {
        const savedWin = global.window.activeAgenticSessionId;
        const savedLs = global.window.localStorage;
        global.window.activeAgenticSessionId = undefined;
        global.window.localStorage = { getItem: () => { throw new Error('Private browsing mode'); } };
        try {
            const root17 = buildCardRoot(completeHtml);
            DiffRenderer.applyRevertAction(root17, 'show-confirm');
            const f17 = makeSessionCaptureFetch();
            let threw = false;
            try {
                await DiffRenderer.applyRevertAction(root17, 'commit', { fetch: f17 });
            } catch (_) {
                threw = true;
            }
            assert(!threw && f17.getBody() !== null && f17.getBody().session_id === '',
                '17.17 localStorage.getItem throw (private-mode) does not crash resolver; session_id is empty string');
        } finally {
            global.window.activeAgenticSessionId = savedWin;
            global.window.localStorage = savedLs;
        }
    }
});

// === Group 18. Hotfix-7 -- envelope session_id flow ===
await group('18. Hotfix-7 envelope session_id flow', async () => {
    // Hotfix-7 wired session_id through the file_write / file_edit envelope so
    // the diff card can read it from data-fdc-session-id on the card root.
    // fdcGetSessionId now resolves: (1) options.sessionId, (2) root attribute,
    // (3) empty string. The window.activeAgenticSessionId and localStorage
    // fallbacks from Hotfix-6 are deleted.

    // Re-eval file-diff-card.js to ensure fdcGetSessionId is in scope.
    // (Group 16/17 already did this via eval; the identifier is available
    // in the surrounding lexical scope from the eval'd module source.)

    // Minimal valid diff envelope shape for renderHtml calls.
    const minimalDiff = {
        path: 'src/index.js',
        operation: 'edit',
        lines: [
            { kind: 'context', old_lineno: 1, new_lineno: 1, text: 'line one' },
            { kind: 'deletion', old_lineno: 2, new_lineno: null, text: 'old line' },
            { kind: 'addition', old_lineno: null, new_lineno: 2, text: 'new line' }
        ],
        old_line_count: 2,
        new_line_count: 2,
        is_create: false
    };

    // ---- 18.1 renderHtml with envelope session_id -> data-fdc-session-id attribute ----
    const envelopeWithSessionId = JSON.stringify({
        summary: 'edit applied',
        diff: minimalDiff,
        session_id: 'default__cascade'
    });
    const DiffRenderer18 = global.window.FileDiffCardRenderer;
    const html18_1 = DiffRenderer18.renderHtml(envelopeWithSessionId, { state: 'complete' });
    assertIncludes(html18_1, 'data-fdc-session-id="default__cascade"',
        '18.1 renderHtml with envelope session_id places it in data-fdc-session-id attribute');

    // ---- 18.2 legacy envelope (no session_id field) -> attribute present but empty ----
    const legacyEnvelope = JSON.stringify({
        summary: 'legacy edit',
        diff: minimalDiff
    });
    const html18_2 = DiffRenderer18.renderHtml(legacyEnvelope, { state: 'complete' });
    assertIncludes(html18_2, 'data-fdc-session-id=""',
        '18.2 legacy envelope (no session_id) produces data-fdc-session-id="" (attribute present, empty)');

    // ---- 18.3 fdcGetSessionId reads from rootEl data-fdc-session-id attribute ----
    const mockRoot18_3 = {
        getAttribute: (attr) => attr === 'data-fdc-session-id' ? 'abc' : null
    };
    const result18_3 = fdcGetSessionId({}, mockRoot18_3);
    assertEqual(result18_3, 'abc',
        '18.3 fdcGetSessionId returns attribute value "abc" from rootEl data-fdc-session-id');

    // ---- 18.4 options.sessionId wins over rootEl attribute ----
    const mockRoot18_4 = {
        getAttribute: (attr) => attr === 'data-fdc-session-id' ? 'attr-value' : null
    };
    const result18_4 = fdcGetSessionId({ sessionId: 'explicit' }, mockRoot18_4);
    assertEqual(result18_4, 'explicit',
        '18.4 options.sessionId wins over data-fdc-session-id attribute when both present');

    // ---- 18.5 cross-engine contamination regression: window.activeAgenticSessionId ignored ----
    // Simulate a Stable-engine session UUID leaking into window. fdcGetSessionId
    // must not read it -- the Hotfix-6 fallbacks were deleted precisely to
    // prevent cross-engine session contamination.
    const origWinProp = global.window.activeAgenticSessionId;
    global.window.activeAgenticSessionId = 'STABLE_ENGINE_UUID';
    try {
        const mockRoot18_5 = {
            getAttribute: (attr) => attr === 'data-fdc-session-id' ? '' : null
        };
        const result18_5 = fdcGetSessionId({}, mockRoot18_5);
        assertEqual(result18_5, '',
            '18.5 window.activeAgenticSessionId is ignored; fdcGetSessionId returns "" for empty-attribute rootEl (Hotfix-6 fallbacks stay deleted)');
    } finally {
        global.window.activeAgenticSessionId = origWinProp;
    }
});

// === Group 19. Hotfix-9: revert POST body includes chat_file ===
await group('19. Hotfix-9: revert POST body includes chat_file', async () => {
    // Hotfix-9 Task 4: the revert POST body must include chat_file sourced
    // from window.currentChat so the backend can append the ide_event message
    // to the correct chat file. When window.currentChat is absent or empty,
    // chat_file is sent as "" -- the backend's Task 2 contract tolerates this
    // (emission is silently skipped; the revert still succeeds).

    // Re-eval file-diff-card.js (with siblings) so the updated applyRevertAction is in scope.
    loadFdcWithSiblings();
    const DiffRenderer19 = global.window.FileDiffCardRenderer;

    // Minimal envelope used across all Group 19 sub-tests.
    const g19Envelope = JSON.stringify({
        summary: "edit applied to 'diffview4.txt'",
        diff: {
            path: 'workspace/diffview4.txt',
            operation: 'edit',
            lines: [
                { kind: 'context', old_lineno: 1, new_lineno: 1, text: 'alpha' },
                { kind: 'deletion', old_lineno: 2, new_lineno: null, text: 'beta' },
                { kind: 'addition', old_lineno: null, new_lineno: 2, text: 'gamma' }
            ],
            old_line_count: 2,
            new_line_count: 2,
            is_create: false
        },
        session_id: 'sess_g19'
    });

    // Shared card-root builder for Group 19 (mirrors Group 17 buildCardRoot).
    const buildG19Root = (html) => {
        const wrap = mockElement('DIV', '');
        wrap.className = 'file-diff-card fdc-root';
        wrap.innerHTML = html;
        const pathMatch = html.match(/<div class="file-diff-card[^"]*"[^>]*data-fdc-path="([^"]*)"/);
        if (pathMatch) wrap.setAttribute('data-fdc-path', pathMatch[1]);
        const opMatch = html.match(/<div class="file-diff-card[^"]*"[^>]*data-fdc-operation-label="([^"]*)"/);
        if (opMatch) wrap.setAttribute('data-fdc-operation-label', opMatch[1]);
        const sidMatch = html.match(/data-fdc-session-id="([^"]*)"/);
        if (sidMatch) wrap.setAttribute('data-fdc-session-id', sidMatch[1]);
        const footer = mockElement('DIV', '');
        footer.className = 'fdc-footer';
        footer.setAttribute('data-fdc-slot', 'revert');
        wrap.appendChild(footer);
        return wrap;
    };

    // Shared mock fetch that captures the parsed POST body.
    const makeG19Fetch = () => {
        let capturedBody = null;
        const fn = async (_url, opts) => {
            capturedBody = JSON.parse(opts.body);
            return {
                ok: true, status: 200,
                json: async () => ({ ok: true, reverted: true, kind: 'reverted', edit_id: 'g19' })
            };
        };
        fn.getBody = () => capturedBody;
        return fn;
    };

    const g19Html = DiffRenderer19.renderHtml(g19Envelope, { state: 'complete' });
    const savedCurrentChat = global.window.currentChat;

    // ---- 19.1 window.currentChat set -> chat_file forwarded in POST body --
    {
        global.window.currentChat = 'diffview4.json';
        const root19_1 = buildG19Root(g19Html);
        DiffRenderer19.applyRevertAction(root19_1, 'show-confirm');
        const f19_1 = makeG19Fetch();
        await DiffRenderer19.applyRevertAction(root19_1, 'commit', {
            fetch: f19_1,
            sessionId: 'sess_g19'
        });
        const body19_1 = f19_1.getBody();
        assert(
            body19_1 !== null
            && body19_1.session_id === 'sess_g19'
            && body19_1.path === 'workspace/diffview4.txt'
            && body19_1.chat_file === 'diffview4.json',
            '19.1 POST body includes chat_file from window.currentChat when set'
        );
    }

    // ---- 19.2 window.currentChat undefined -> chat_file is "" (no exception)
    {
        global.window.currentChat = undefined;
        const root19_2 = buildG19Root(g19Html);
        DiffRenderer19.applyRevertAction(root19_2, 'show-confirm');
        const f19_2 = makeG19Fetch();
        let threw19_2 = false;
        try {
            await DiffRenderer19.applyRevertAction(root19_2, 'commit', {
                fetch: f19_2,
                sessionId: 'sess_g19'
            });
        } catch (_) {
            threw19_2 = true;
        }
        const body19_2 = f19_2.getBody();
        assert(
            !threw19_2
            && body19_2 !== null
            && body19_2.chat_file === '',
            '19.2 POST body has chat_file="" when window.currentChat is undefined; no exception thrown'
        );
    }

    // ---- 19.3 window.currentChat "" -> chat_file is "" ----------------------
    {
        global.window.currentChat = '';
        const root19_3 = buildG19Root(g19Html);
        DiffRenderer19.applyRevertAction(root19_3, 'show-confirm');
        const f19_3 = makeG19Fetch();
        await DiffRenderer19.applyRevertAction(root19_3, 'commit', {
            fetch: f19_3,
            sessionId: 'sess_g19'
        });
        const body19_3 = f19_3.getBody();
        assert(
            body19_3 !== null && body19_3.chat_file === '',
            '19.3 POST body has chat_file="" when window.currentChat is empty string'
        );
    }

    // Restore window.currentChat to its prior state.
    global.window.currentChat = savedCurrentChat;
});

await group('21. Hotfix-10a -- SequentialRenderer rebuild_tool_anchor branch', () => {
    // Hotfix-10a Task 1 Part A: SequentialRenderer.render() must emit a
    // placeholder <div> element when given a content part of type
    // '__rebuild_tool_anchor'. The placeholder carries the tool_use_id in a
    // data-rebuild-tool-anchor attribute so app.js's post-DOM-swap remount
    // can locate it and replace it with the real tool-result-card -- thereby
    // preserving content_parts array order across reload (Defect B-prime).

    // Load js/renderer.js into the test harness scope. The renderer module
    // attaches SequentialRenderer to the global namespace via class declaration
    // in non-strict eval'd code, but to be safe we read the source and ensure
    // the class is available locally.
    const rendererPath = path.join(__dirname, '..', 'js', 'renderer.js');
    const rendererSrc = fs.readFileSync(rendererPath, 'utf-8');
    // Stub the legacy formatter that SequentialRenderer's text branch calls.
    // We never feed text parts in these tests; the stub guards against
    // accidental dependency leakage if a future test adds a text part.
    if (typeof global.formatAIResponseSafe !== 'function') {
        global.formatAIResponseSafe = (s, _id) => String(s == null ? '' : s);
    }
    // class declarations in eval'd code stay scoped to the eval; append a
    // global assignment to lift the class out so the test can reference it.
    const rendererSrcWithExport = rendererSrc +
        '\n;global.__SequentialRendererForTest = (typeof SequentialRenderer !== "undefined") ? SequentialRenderer : null;';
    eval(rendererSrcWithExport);
    const SequentialRendererRef = global.__SequentialRendererForTest;

    assert(SequentialRendererRef && typeof SequentialRendererRef.render === 'function',
        '21.0 SequentialRenderer.render is reachable from harness');

    // 21.1 -- single anchor part renders as expected placeholder div.
    const html_21_1 = SequentialRendererRef.render(
        [{ type: '__rebuild_tool_anchor', tool_use_id: 'tool-abc' }],
        'msg-1'
    );
    assertIncludes(html_21_1, 'class="rebuild-tool-anchor"',
        '21.1a anchor renders with rebuild-tool-anchor class');
    assertIncludes(html_21_1, 'data-rebuild-tool-anchor="tool-abc"',
        '21.1b anchor carries data-rebuild-tool-anchor attribute with tool_use_id');

    // 21.2 -- anchor parts interleave with thought parts in array order.
    // Use thought parts (not text) so we do not depend on formatAIResponseSafe
    // semantics. Each thought block emits .content-part-thought; each anchor
    // emits a div with data-rebuild-tool-anchor. Order is verified by
    // substring index comparison on the resulting HTML.
    const html_21_2 = SequentialRendererRef.render([
        { type: 'thought', text: 'first-thought' },
        { type: '__rebuild_tool_anchor', tool_use_id: 'tool-A' },
        { type: 'thought', text: 'second-thought' },
        { type: '__rebuild_tool_anchor', tool_use_id: 'tool-B' },
        { type: 'thought', text: 'third-thought' },
    ], 'msg-2');

    const idxFirstThought = html_21_2.indexOf('first-thought');
    const idxAnchorA = html_21_2.indexOf('data-rebuild-tool-anchor="tool-A"');
    const idxSecondThought = html_21_2.indexOf('second-thought');
    const idxAnchorB = html_21_2.indexOf('data-rebuild-tool-anchor="tool-B"');
    const idxThirdThought = html_21_2.indexOf('third-thought');

    assert(idxFirstThought !== -1 && idxAnchorA !== -1 && idxSecondThought !== -1 &&
           idxAnchorB !== -1 && idxThirdThought !== -1,
        '21.2a all five interleaved parts present in output');
    assert(idxFirstThought < idxAnchorA &&
           idxAnchorA < idxSecondThought &&
           idxSecondThought < idxAnchorB &&
           idxAnchorB < idxThirdThought,
        '21.2b output preserves array order [thought, anchor, thought, anchor, thought]');

    // 21.3 -- anchor with empty tool_use_id is skipped (no
    // data-rebuild-tool-anchor="" attribute appears in output).
    const html_21_3 = SequentialRendererRef.render(
        [{ type: '__rebuild_tool_anchor', tool_use_id: '' }],
        'msg-3'
    );
    assertNotIncludes(html_21_3, 'data-rebuild-tool-anchor=""',
        '21.3 anchor with empty tool_use_id produces no empty-attribute div');
    assertNotIncludes(html_21_3, 'rebuild-tool-anchor',
        '21.3b anchor with empty tool_use_id is fully skipped (no class either)');

    // 21.4 -- anchor with missing tool_use_id field (undefined) is skipped.
    const html_21_4 = SequentialRendererRef.render(
        [{ type: '__rebuild_tool_anchor' }],
        'msg-4'
    );
    assertNotIncludes(html_21_4, 'rebuild-tool-anchor',
        '21.4 anchor with undefined tool_use_id is fully skipped');

    // 21.5 -- tool_use_id with characters requiring HTML attribute escaping
    // round-trips safely. The raw quote MUST NOT appear unescaped inside
    // the attribute value (which would break attribute parsing or open XSS).
    const html_21_5 = SequentialRendererRef.render(
        [{ type: '__rebuild_tool_anchor', tool_use_id: 'tool"abc' }],
        'msg-5'
    );
    // The unescaped sequence `"abc"` followed by a space or > would close the
    // attribute. Verify the literal raw `tool"abc"` substring (with the
    // unescaped middle quote) is NOT present in any attribute context.
    assertNotIncludes(html_21_5, '"tool"abc"',
        '21.5a raw unescaped tool_use_id with quote does not appear in attribute');
    // Confirm the escaped form IS present (escapeHtml renders `"` as `&quot;`).
    assertIncludes(html_21_5, 'data-rebuild-tool-anchor="tool&quot;abc"',
        '21.5b tool_use_id with quote is HTML-escaped inside attribute');
});

await group('22. Hotfix-10a -- app.js anchor wiring tripwires (Tier B static-text)', () => {
    // Hotfix-10a Task 1 Parts B + C: js/app.js's persistence-render path must
    // (a) transform tool_use/tool_result content parts into anchor parts before
    // calling SequentialRenderer.render(), and (b) locate each anchor in the
    // rendered DOM via data-rebuild-tool-anchor attribute selector and replace
    // it with the mounted tool-result-card (instead of blind-appending). The
    // harness cannot eval-load js/app.js (closure-bound, ES6 imports) so these
    // assertions are static-text tripwires per feedback_test_harness_reachability.md
    // Tier B contract: they detect regressions of the wiring without exercising
    // the runtime behavior. The runtime behavior is verified by the post-Task-1
    // AI Smoke Tester step under CLAUDE.md §23.

    const appJsPath = path.join(__dirname, '..', 'js', 'app.js');
    const appJsSrc = fs.readFileSync(appJsPath, 'utf-8');
    const appJsLines = appJsSrc.split('\n');

    // 22.1 -- the anchor-emit token appears in the transform site
    // (approximate window 540 to 600 to tolerate line drift; window
    // adjusted from prior 480-540 after Hotfix-10 inserted the
    // applyDiffCardStaleness definition above pollHistory).
    const transformWindow = appJsLines.slice(540, 600).join('\n');
    assertIncludes(transformWindow, '__rebuild_tool_anchor',
        '22.1 js/app.js transform site contains __rebuild_tool_anchor token');

    // 22.2 -- the data-attribute selector token appears in the remount site
    // (approximate window 700 to 770 to tolerate line drift; window
    // adjusted from prior 620-700 after Hotfix-10 line shift).
    const remountWindow = appJsLines.slice(700, 770).join('\n');
    assertIncludes(remountWindow, 'data-rebuild-tool-anchor',
        '22.2 js/app.js remount site contains data-rebuild-tool-anchor selector');

    // 22.3 -- regression-lock for the persistence-render filter only.
    // The transform window (540-600) must NOT contain the legacy filter
    // pattern -- the transform must have REPLACED the filter, not augmented
    // it. The live-stream finalize-pass elsewhere in app.js (Hotfix-5
    // reinsertion path) uses a different ordering mechanism (positional
    // insertBefore walking finalContentArray) and is explicitly out of
    // scope for Hotfix-10a per the orchestrator MD.
    assertNotIncludes(transformWindow,
        "p.type !== 'tool_use' && p.type !== 'tool' && p.type !== 'tool_result'",
        '22.3 js/app.js persistence-render transform site no longer contains the legacy filter pattern');

    // 22.4 -- the remount uses CSS.escape for safe attribute selector
    // construction (defense against tool_use_ids with special characters).
    assertIncludes(appJsSrc, 'CSS.escape(toolUseId)',
        '22.4 js/app.js remount uses CSS.escape(toolUseId) for attribute selector');
});

await group('23. Hotfix-10 -- stale-button click guard (Tier A behavioral)', async () => {
    // Hotfix-10: when a .fdc-root carries data-fdc-stale="true", calling
    // applyRevertAction with action='commit' MUST early-return WITHOUT firing
    // the backend fetch. This is the defense-in-depth layer behind the CSS
    // disabled-state styling (production: click delegation in
    // fdcInstallClickDelegation also short-circuits on the same attribute,
    // but that path is unreachable from the eval-based harness).
    //
    // Re-eval file-diff-card.js (with siblings) so the latest applyRevertAction is in scope.
    loadFdcWithSiblings();
    const DiffRenderer23 = global.window.FileDiffCardRenderer;

    // Minimal envelope shared across sub-tests.
    const g23Envelope = JSON.stringify({
        summary: "edit applied to 'stale.txt'",
        diff: {
            path: 'workspace/stale.txt',
            operation: 'edit',
            lines: [
                { kind: 'addition', old_lineno: null, new_lineno: 1, text: 'new line' }
            ],
            old_line_count: 0,
            new_line_count: 1,
            is_create: false
        },
        session_id: 'sess_g23'
    });

    // Card-root builder mirrors the Group 19 buildG19Root pattern.
    const buildG23Root = (html, opts) => {
        const wrap = mockElement('DIV', '');
        wrap.className = 'file-diff-card fdc-root';
        wrap.innerHTML = html;
        const pathMatch = html.match(/<div class="file-diff-card[^"]*"[^>]*data-fdc-path="([^"]*)"/);
        if (pathMatch) wrap.setAttribute('data-fdc-path', pathMatch[1]);
        const opMatch = html.match(/<div class="file-diff-card[^"]*"[^>]*data-fdc-operation-label="([^"]*)"/);
        if (opMatch) wrap.setAttribute('data-fdc-operation-label', opMatch[1]);
        const sidMatch = html.match(/data-fdc-session-id="([^"]*)"/);
        if (sidMatch) wrap.setAttribute('data-fdc-session-id', sidMatch[1]);
        if (opts && opts.stale === true) wrap.setAttribute('data-fdc-stale', 'true');
        // Footer slot (the harness's insertAdjacentHTML shim does not
        // recursively materialize nested children, so we attach the slot
        // directly so applyRevertAction's fdcGetFooterEl finds it).
        const footer = mockElement('DIV', '');
        footer.className = 'fdc-footer';
        footer.setAttribute('data-fdc-slot', 'revert');
        wrap.appendChild(footer);
        return wrap;
    };

    // Mock fetch that records every invocation.
    const makeG23Fetch = () => {
        let calls = 0;
        const fn = async (_url, _opts) => {
            calls += 1;
            return {
                ok: true, status: 200,
                json: async () => ({ ok: true, reverted: true, kind: 'reverted', edit_id: 'g23' })
            };
        };
        fn.calls = () => calls;
        return fn;
    };

    const g23Html = DiffRenderer23.renderHtml(g23Envelope, { state: 'complete' });

    // ---- 23.1 stale card commit -> fetch NOT invoked --------------------
    {
        const root23_1 = buildG23Root(g23Html, { stale: true });
        const f23_1 = makeG23Fetch();
        await DiffRenderer23.applyRevertAction(root23_1, 'commit', {
            fetch: f23_1,
            sessionId: 'sess_g23'
        });
        assert(
            f23_1.calls() === 0,
            '23.1 stale card commit early-returns; backend fetch NOT invoked'
        );
    }

    // ---- 23.2 non-stale card commit -> fetch IS invoked -----------------
    {
        const root23_2 = buildG23Root(g23Html, { stale: false });
        const f23_2 = makeG23Fetch();
        await DiffRenderer23.applyRevertAction(root23_2, 'commit', {
            fetch: f23_2,
            sessionId: 'sess_g23'
        });
        assert(
            f23_2.calls() === 1,
            '23.2 non-stale card commit fires backend fetch exactly once'
        );
    }

    // ---- 23.3 attribute absent -> active behavior (default) -------------
    {
        // buildG23Root with no opts argument -> attribute never set.
        const root23_3 = buildG23Root(g23Html);
        const f23_3 = makeG23Fetch();
        await DiffRenderer23.applyRevertAction(root23_3, 'commit', {
            fetch: f23_3,
            sessionId: 'sess_g23'
        });
        assert(
            f23_3.calls() === 1
            && root23_3.hasAttribute('data-fdc-stale') === false,
            '23.3 attribute absent (never set) treats card as active; fetch fires'
        );
    }
});

await group('24. Hotfix-10 -- staleness walk in app.js (Tier B static-text)', () => {
    // Hotfix-10: the per-path staleness walk lives in js/app.js, which is
    // unreachable from the eval-based harness (closure-bound, ES module
    // imports). Per feedback_test_harness_reachability.md Tier B contract,
    // these assertions detect regressions of the wiring without exercising
    // the runtime behavior. The runtime behavior is verified by the
    // post-Task-1 + Task-2 AI Smoke Tester step under CLAUDE.md §23.
    const appJsPath24 = path.join(__dirname, '..', 'js', 'app.js');
    const appJsSrc24 = fs.readFileSync(appJsPath24, 'utf-8');

    // 24.1 -- staleness walk function or block calls the canonical selector.
    assertIncludes(appJsSrc24, "querySelectorAll('.fdc-root[data-fdc-path]')",
        "24.1 js/app.js contains querySelectorAll('.fdc-root[data-fdc-path]') call");

    // 24.2 -- the `data-fdc-stale` token appears in at least three places
    // (definition site + at least two of the three invocation sites or
    // attribute-set/clear pairs within the function body).
    const staleMatches = appJsSrc24.match(/data-fdc-stale/g) || [];
    assert(staleMatches.length >= 3,
        `24.2 js/app.js contains data-fdc-stale token in >=3 places (found ${staleMatches.length})`);

    // 24.3 -- the staleness walk is invoked in proximity (within ~30 lines)
    // of the existing Rebuild remount loop. The remount loop landed at
    // Hotfix-10a (commit 2ea20e6) and uses CSS.escape(toolUseId) on the
    // remount-anchor selector; we anchor proximity off that token.
    const lines24 = appJsSrc24.split('\n');
    const remountAnchorIdx = lines24.findIndex((l) => l.indexOf('CSS.escape(toolUseId)') !== -1);
    assert(remountAnchorIdx !== -1,
        '24.3a js/app.js Rebuild remount-anchor site (CSS.escape(toolUseId)) is locatable');
    if (remountAnchorIdx !== -1) {
        // Window sized to cover the remount-loop body + closing braces +
        // the inline doc-block + the immediate post-loop invocation site.
        // Wider than the base ~30 to allow the explanatory comment block
        // documenting why the walk fires here without sacrificing the
        // proximity intent.
        const window24 = lines24
            .slice(Math.max(0, remountAnchorIdx - 5), remountAnchorIdx + 60)
            .join('\n');
        assertIncludes(window24, 'applyDiffCardStaleness',
            '24.3b applyDiffCardStaleness invocation appears in proximity to the remount-anchor site');
    }
});

// ============================================================================
// Group 25. Q1 -- Tool Result Card path chip click + keyboard handler
// ============================================================================
//
// Q1 makes the PATH chip in tool-result-card.js interactive: clicking the
// chip (or pressing Enter / Space when focused) invokes
// `window.openFileInEditor(path)` so the user can jump from a tool-result
// card to the affected file in the editor pane. Tests verify:
//
//   - The PATH chip rendered HTML carries the accessibility scaffolding
//     (role=button, tabindex=0, aria-label, data-trc-path-chip,
//     data-testid="trc-path-chip", data-trc-path).
//   - The exposed helper `openPathInEditor` invokes window.openFileInEditor
//     when present, no-ops cleanly with a console.warn when absent, and
//     does not throw when the global is missing.
//   - The chip activation handler (extracted as a callable for harness
//     reachability per feedback_test_harness_reachability.md Tier A)
//     reads the data-trc-path attribute from the chip element and routes
//     to openPathInEditor on click, on Enter, and on Space; ignores Tab
//     and other unrelated keys.
// ============================================================================

await group('25. Q1 -- TRC path chip click + keyboard handler', () => {
    const TRC = global.window.ToolResultCardRenderer;

    // ---- 25.0 (precondition) -- rendered PATH chip carries scaffolding ----
    const renderedPath = TRC.renderToolResultCardHtml({
        toolUseId: 'q1-25-0',
        toolName: 'file_read',
        toolInput: { path: 'workspace/example.py' },
        content: 'short result',
        isError: false,
        state: 'complete',
    });
    assertIncludes(renderedPath, 'role="button"',
        '25.0a PATH chip carries role="button"');
    assertIncludes(renderedPath, 'tabindex="0"',
        '25.0b PATH chip carries tabindex="0"');
    assertIncludes(renderedPath, 'aria-label="Open example.py in editor"',
        '25.0c PATH chip carries basename-aware aria-label');
    assertIncludes(renderedPath, 'data-trc-path-chip',
        '25.0d PATH chip carries data-trc-path-chip marker');
    assertIncludes(renderedPath, 'data-testid="trc-path-chip"',
        '25.0e PATH chip carries data-testid="trc-path-chip" per ADR-003 §23.3');
    assertIncludes(renderedPath, 'data-trc-path="workspace/example.py"',
        '25.0f PATH chip carries data-trc-path with full path payload');

    // The chip-button accessibility attributes attach to the PATH variant
    // ONLY -- non-PATH labels (CMD / PATTERN / QUERY / URL) stay static.
    const renderedCmd = TRC.renderToolResultCardHtml({
        toolUseId: 'q1-25-0-cmd',
        toolName: 'bash',
        toolInput: { command: 'echo hi' },
        content: 'hi',
        isError: false,
        state: 'complete',
    });
    assertNotIncludes(renderedCmd, 'data-trc-path-chip',
        '25.0g non-PATH label rows do NOT carry data-trc-path-chip');
    assertNotIncludes(renderedCmd, 'data-testid="trc-path-chip"',
        '25.0h non-PATH label rows do NOT carry trc-path-chip testid');

    // ---- 25.1 click invokes window.openFileInEditor with path ----
    {
        let calls = [];
        global.window.openFileInEditor = (p) => { calls.push(p); };
        TRC.handleTrcPathChipActivation({
            target: {
                getAttribute(k) { return k === 'data-trc-path'
                    ? 'workspace/click-target.py' : null; },
                hasAttribute(k) { return k === 'data-trc-path-chip'; },
            },
            type: 'click',
        });
        assert(calls.length === 1 && calls[0] === 'workspace/click-target.py',
            '25.1 click on path chip invokes openFileInEditor with full path');
        delete global.window.openFileInEditor;
    }

    // ---- 25.2 missing global -> console.warn, no throw ----
    {
        delete global.window.openFileInEditor;
        const origWarn = console.warn;
        let warnCalls = 0;
        let warnArgsContainsPath = false;
        console.warn = function (...args) {
            warnCalls += 1;
            for (const a of args) {
                if (typeof a === 'string' && a.indexOf('missing-global.py') !== -1) {
                    warnArgsContainsPath = true;
                }
            }
        };
        let threw = false;
        try {
            TRC.openPathInEditor('missing-global.py');
        } catch (_) {
            threw = true;
        }
        console.warn = origWarn;
        assert(threw === false,
            '25.2a openPathInEditor does NOT throw when window.openFileInEditor is absent');
        assert(warnCalls >= 1 && warnArgsContainsPath,
            '25.2b openPathInEditor logs a console.warn naming the path on absent global');
    }

    // ---- 25.3 Enter keydown fires the same action as click ----
    {
        let calls = [];
        global.window.openFileInEditor = (p) => { calls.push(p); };
        let preventedDefault = false;
        TRC.handleTrcPathChipActivation({
            target: {
                getAttribute(k) { return k === 'data-trc-path'
                    ? 'workspace/enter-target.py' : null; },
                hasAttribute(k) { return k === 'data-trc-path-chip'; },
            },
            type: 'keydown',
            key: 'Enter',
            preventDefault() { preventedDefault = true; },
        });
        assert(calls.length === 1 && calls[0] === 'workspace/enter-target.py',
            '25.3a Enter keydown invokes openFileInEditor with the chip path');
        assert(preventedDefault === true,
            '25.3b Enter keydown calls preventDefault to suppress browser default');
        delete global.window.openFileInEditor;
    }

    // ---- 25.4 Space keydown fires the same action as click ----
    {
        let calls = [];
        global.window.openFileInEditor = (p) => { calls.push(p); };
        let preventedDefault = false;
        TRC.handleTrcPathChipActivation({
            target: {
                getAttribute(k) { return k === 'data-trc-path'
                    ? 'workspace/space-target.py' : null; },
                hasAttribute(k) { return k === 'data-trc-path-chip'; },
            },
            type: 'keydown',
            key: ' ',
            preventDefault() { preventedDefault = true; },
        });
        assert(calls.length === 1 && calls[0] === 'workspace/space-target.py',
            '25.4a Space keydown invokes openFileInEditor with the chip path');
        assert(preventedDefault === true,
            '25.4b Space keydown calls preventDefault to suppress page-scroll default');
        delete global.window.openFileInEditor;
    }

    // ---- 25.5 Tab keydown does NOT fire the action ----
    {
        let calls = [];
        global.window.openFileInEditor = (p) => { calls.push(p); };
        let preventedDefault = false;
        TRC.handleTrcPathChipActivation({
            target: {
                getAttribute(k) { return k === 'data-trc-path'
                    ? 'workspace/tab-target.py' : null; },
                hasAttribute(k) { return k === 'data-trc-path-chip'; },
            },
            type: 'keydown',
            key: 'Tab',
            preventDefault() { preventedDefault = true; },
        });
        assert(calls.length === 0,
            '25.5a Tab keydown does NOT invoke openFileInEditor (Enter/Space only)');
        assert(preventedDefault === false,
            '25.5b Tab keydown does NOT call preventDefault (browser focus traversal preserved)');
        delete global.window.openFileInEditor;
    }
});

// ============================================================================
// Group 26. Q1 -- File Diff Card header path chip click + keyboard handler
// ============================================================================
//
// The file-diff-card header band's path cell becomes interactive under Q1
// with the same contract as the TRC PATH chip but namespaced with the
// `fdc-` prefix to match the rest of the file-diff-card module surface.
// Tests mirror Group 25 against the FileDiffCardRenderer module.
// ============================================================================

await group('26. Q1 -- FDC header path chip click + keyboard handler', () => {
    const FDC = global.window.FileDiffCardRenderer;

    const g26Envelope = JSON.stringify({
        summary: "edit applied to 'q1.txt'",
        diff: {
            path: 'workspace/q1.txt',
            operation: 'edit',
            lines: [
                { kind: 'addition', old_lineno: null, new_lineno: 1, text: 'first line' }
            ],
            old_line_count: 0,
            new_line_count: 1,
            is_create: false
        },
        session_id: 'sess_q1_26'
    });

    const renderedDiff = FDC.renderHtml(g26Envelope, { state: 'complete' });

    // ---- 26.0 (precondition) -- header path cell carries scaffolding ----
    assertIncludes(renderedDiff, 'role="button"',
        '26.0a FDC header path cell carries role="button"');
    assertIncludes(renderedDiff, 'tabindex="0"',
        '26.0b FDC header path cell carries tabindex="0"');
    assertIncludes(renderedDiff, 'aria-label="Open q1.txt in editor"',
        '26.0c FDC header path cell carries basename-aware aria-label');
    assertIncludes(renderedDiff, 'data-fdc-path-chip',
        '26.0d FDC header path cell carries data-fdc-path-chip marker');
    assertIncludes(renderedDiff, 'data-testid="fdc-path-chip"',
        '26.0e FDC header path cell carries data-testid="fdc-path-chip" per ADR-003 §23.3');

    // ---- 26.1 click invokes window.openFileInEditor with path ----
    {
        let calls = [];
        global.window.openFileInEditor = (p) => { calls.push(p); };
        FDC.handleFdcPathChipActivation({
            target: {
                getAttribute(k) { return k === 'data-fdc-path'
                    ? 'workspace/q1-click.txt' : null; },
                hasAttribute(k) { return k === 'data-fdc-path-chip'; },
            },
            type: 'click',
        });
        assert(calls.length === 1 && calls[0] === 'workspace/q1-click.txt',
            '26.1 click on FDC header path chip invokes openFileInEditor');
        delete global.window.openFileInEditor;
    }

    // ---- 26.2 missing global -> console.warn, no throw ----
    {
        delete global.window.openFileInEditor;
        const origWarn = console.warn;
        let warnCalls = 0;
        let warnArgsContainsPath = false;
        console.warn = function (...args) {
            warnCalls += 1;
            for (const a of args) {
                if (typeof a === 'string' && a.indexOf('q1-missing.txt') !== -1) {
                    warnArgsContainsPath = true;
                }
            }
        };
        let threw = false;
        try {
            FDC.handleFdcPathChipActivation({
                target: {
                    getAttribute(k) { return k === 'data-fdc-path'
                        ? 'q1-missing.txt' : null; },
                    hasAttribute(k) { return k === 'data-fdc-path-chip'; },
                },
                type: 'click',
            });
        } catch (_) {
            threw = true;
        }
        console.warn = origWarn;
        assert(threw === false,
            '26.2a FDC click does NOT throw when window.openFileInEditor is absent');
        assert(warnCalls >= 1 && warnArgsContainsPath,
            '26.2b FDC click logs console.warn naming the path on absent global');
    }

    // ---- 26.3 Enter keydown fires the same action as click ----
    {
        let calls = [];
        global.window.openFileInEditor = (p) => { calls.push(p); };
        let preventedDefault = false;
        FDC.handleFdcPathChipActivation({
            target: {
                getAttribute(k) { return k === 'data-fdc-path'
                    ? 'workspace/q1-enter.txt' : null; },
                hasAttribute(k) { return k === 'data-fdc-path-chip'; },
            },
            type: 'keydown',
            key: 'Enter',
            preventDefault() { preventedDefault = true; },
        });
        assert(calls.length === 1 && calls[0] === 'workspace/q1-enter.txt',
            '26.3a Enter keydown invokes openFileInEditor on FDC chip');
        assert(preventedDefault === true,
            '26.3b Enter keydown calls preventDefault on FDC chip');
        delete global.window.openFileInEditor;
    }

    // ---- 26.4 Space keydown fires the same action as click ----
    {
        let calls = [];
        global.window.openFileInEditor = (p) => { calls.push(p); };
        let preventedDefault = false;
        FDC.handleFdcPathChipActivation({
            target: {
                getAttribute(k) { return k === 'data-fdc-path'
                    ? 'workspace/q1-space.txt' : null; },
                hasAttribute(k) { return k === 'data-fdc-path-chip'; },
            },
            type: 'keydown',
            key: ' ',
            preventDefault() { preventedDefault = true; },
        });
        assert(calls.length === 1 && calls[0] === 'workspace/q1-space.txt',
            '26.4a Space keydown invokes openFileInEditor on FDC chip');
        assert(preventedDefault === true,
            '26.4b Space keydown calls preventDefault on FDC chip');
        delete global.window.openFileInEditor;
    }

    // ---- 26.5 Tab keydown does NOT fire the action ----
    {
        let calls = [];
        global.window.openFileInEditor = (p) => { calls.push(p); };
        let preventedDefault = false;
        FDC.handleFdcPathChipActivation({
            target: {
                getAttribute(k) { return k === 'data-fdc-path'
                    ? 'workspace/q1-tab.txt' : null; },
                hasAttribute(k) { return k === 'data-fdc-path-chip'; },
            },
            type: 'keydown',
            key: 'Tab',
            preventDefault() { preventedDefault = true; },
        });
        assert(calls.length === 0,
            '26.5a Tab keydown does NOT invoke openFileInEditor on FDC chip');
        assert(preventedDefault === false,
            '26.5b Tab keydown does NOT call preventDefault on FDC chip');
        delete global.window.openFileInEditor;
    }
});

// ============================================================================
// Summary
// ============================================================================

process.stdout.write('\n==============================================\n');
process.stdout.write(`Tool Result Card Tests: ${passed}/${totalTests} passed`);
if (failed > 0) {
    process.stdout.write(` (${failed} FAILED)\n\nFailures:\n`);
    failures.forEach(f => process.stdout.write(`  - ${f}\n`));
    process.exit(1);
} else {
    process.stdout.write(' -- ALL PASS\n');
    process.exit(0);
}

})();
