/*
 * phonelayout -- the checks a browser on this machine cannot make.
 *
 * Run: node --test tests/test_phone_shell.js
 *
 * >>> WHY THIS FILE EXISTS, AND WHAT IT IS AND IS NOT. <<<
 *
 * tests/test_phone_shell.py drives a real headless Chrome and measures a real
 * layout. It is the better test and it covers the behaviour. But a headless
 * browser has no address bar, and that is exactly the bug plan decision 7 is
 * about. Measured on this machine, 2026-09-16, at 390x844:
 *
 *     {"vh":844, "dvh":844, "svh":844, "lvh":844, "inner":844}
 *
 * All four viewport units are the same number, so NO assertion in a browser
 * here can tell a correct `100dvh` shell from the broken `100vh` one that put
 * the bottom of the IDE below the fold on the human's phone. On a real phone
 * they differ, and that difference is the whole slice.
 *
 * So the control for that one decision has to read the stylesheet. These are
 * source-text assertions and that is a weaker kind of test: they prove a
 * declaration is present and correctly ordered, not that a browser honoured
 * it. They are here because the alternative is no control at all, and a
 * decision guarded by nothing is how `100vh` survived in the first place.
 * Each one is written to go RED if the declaration it guards is removed --
 * proven by removing it, in this slice's handback.
 */

'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const read = (...parts) => fs.readFileSync(path.join(ROOT, ...parts), 'utf-8');

const MAIN_CSS = read('styles', 'main.css');
const SHELL_CSS = read('js', 'components', 'phone-shell.css');
const SHEET_CONTROLS_CSS = read('js', 'components', 'phone-sheet-controls.css');
/* The phone chrome's stylesheets as one text: the shell, and the way out of
 * its sheets, which was split out of it at the size ceiling (sec-9). */
const PHONE_CSS = SHELL_CSS + '\n' + SHEET_CONTROLS_CSS;
const SHELL_JS = read('js', 'components', 'phone-shell.js');
const PINNED_JS = read('js', 'components', 'approval-pinned.js');
const SHEET_CONTROLS_JS = read('js', 'components', 'phone-sheet-controls.js');
const INDEX_HTML = read('index.html');
const DASHBOARD_PY = read('tools', 'cc-relay', 'lib', 'dashboard_render.py');

/* The zoom policy, written once here and compared against every page that
 * states one. Retyping it in each assertion would let this file agree with
 * itself about the wrong string. */
const ZOOM_POLICY =
    'width=device-width, initial-scale=1, minimum-scale=1, maximum-scale=5, user-scalable=yes';


// ---------------------------------------------------------------------------
// 1. Decision 7: the shell is the VISIBLE viewport.
// ---------------------------------------------------------------------------

/* The body of the `.ide` rule, so a `100vh` somewhere else in the file cannot
 * stand in for the one that matters. */
function ideRuleBody(css) {
    const start = css.indexOf('\n.ide {');
    assert.notStrictEqual(start, -1, 'styles/main.css has no `.ide {` rule any more');
    const end = css.indexOf('\n}', start);
    assert.notStrictEqual(end, -1, 'the .ide rule is not closed');
    return css.slice(start, end);
}

test('the IDE shell is sized in dvh, with a vh fallback, in that order', () => {
    const body = ideRuleBody(MAIN_CSS);
    const vh = body.indexOf('height: 100vh;');
    const dvh = body.indexOf('height: 100dvh;');

    assert.notStrictEqual(
        dvh, -1,
        'THE BUG IS BACK: .ide is not sized in 100dvh. On a phone, 100vh is the ' +
        'screen with the address bar hidden, so the bottom of the IDE -- the ' +
        'composer and the approval buttons -- ends up below the fold.');
    assert.notStrictEqual(
        vh, -1,
        'the 100vh fallback is gone. A browser that cannot parse dvh now gets no ' +
        'height at all, which is worse than the bug this replaced.');
    assert.ok(
        vh < dvh,
        'the fallback is AFTER the dvh line, so it overrides it and every browser ' +
        'gets the broken value. Order is the whole mechanism here.');
});

/* ---------------------------------------------------------------------------
 * The tree-wide sweep, replacing the test that used to sit here.
 *
 * The old test was named "nothing else in the IDE shell is pinned to 100vh"
 * but its body read exactly ONE file (phone-shell.css). The name claimed a
 * sweep; the body checked a file; a reader takes the name. That gap is why
 * three live offenders -- styles/a3-disable-modal.css:27,
 * styles/bypass-consent-modal.css:33, js/components/phone-mode.css:159 --
 * sat in the tree with this test green the whole time. Fixing those three
 * rules behind a one-file control buys nothing: the fourth lands next month.
 * This sweep walks every shipping CSS file instead, and reports its own
 * denominator so a future regression to "one file" (or zero) fails loudly
 * rather than passing quietly, which is exactly the shape of the defect
 * this replaces.
 * ------------------------------------------------------------------------ */

const CSS_SWEEP_ROOTS = ['styles', 'js'];

/* Sized against this tree's current count (45 files, 1554 leaf rule blocks,
 * measured 2026-09-16) with margin for ordinary churn, but far above what a
 * regression to a single file (phone-shell.css alone: 63 blocks) or a broken
 * walk (0) could produce. The floor exists to catch exactly the failure mode
 * that let this test's predecessor pass while offenders sat in the tree. */
const CSS_SWEEP_MIN_FILES = 40;
const CSS_SWEEP_MIN_BLOCKS = 800;

function walkCssFiles(dir, out) {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
            walkCssFiles(full, out);
        } else if (entry.isFile() && entry.name.endsWith('.css')) {
            out.push(full);
        }
    }
    return out;
}

/* CSS has no line-comment form, only /* ... *\/, so a single global strip
 * removes every comment in one pass. Without this, a docstring that
 * DISCUSSES 100vh in prose (styles/main.css's .ide explanation,
 * phone-shell.css's pointer-to-main.css note) reads as code. */
function stripCssComments(css) {
    return css.replace(/\/\*[\s\S]*?\*\//g, '');
}

/* A "rule block" is defined here as ONE LEVEL'S OWN flat declaration list:
 * the text inside a selector's, keyframe stop's or at-rule's braces, minus
 * the spans of any blocks nested inside it and minus those children's
 * preludes. Every level that carries declarations of its own is a block,
 * WHETHER OR NOT it also contains children -- a rule using native CSS
 * nesting is judged on its own declarations and its nested rules are judged
 * on theirs, separately. (Before R4 the two were exclusive: a level with
 * children was descended into and its own declarations were discarded, which
 * is how a genuine unpaired 100vh in them came back green.) A level with
 * children and NO declarations of its own -- an ordinary @media wrapper --
 * contributes nothing but its children, so the denominator does not gain
 * empty entries.
 *
 * A child's declarations never pair its parent's: `height: 100vh` on a rule
 * is not answered by a `height: 100dvh` inside that rule's `&:hover`, on the
 * real page or here. Two sibling selectors that merely share an enclosing
 * @media are likewise not "the same rule block" -- each is judged alone.
 *
 * This also means a bare 100vh inside a desktop-only @media is flagged
 * exactly like one at the top level: this sweep does not attempt to classify
 * a media condition as "can never reach a phone" (that classification is
 * itself the class of bug this slice exists to remove), so it flags every
 * bare 100vh and leaves the phone-reachability judgment to the human
 * reviewing the failure. A child's PRELUDE is never read as the parent's
 * declaration text either, so a `@media (min-height: 100vh)` condition
 * cannot make an offender of the rule that encloses it. Verified 2026-09-16:
 * none of the three current offenders, nor any other 100vh site in this
 * tree, sits inside any @media block, so this design makes no live
 * difference today. */
/* Returns the index just past the quoted-string span that starts at
 * `text[start]` (start points at the opening `'` or `"`), respecting a
 * backslash escape. A CSS string cannot span a real newline (only an
 * escaped one), so a quote with no matching close before the next newline
 * is malformed -- decision, stated here because the dispatch requires one:
 * treat everything from the opening quote up to (but not including) that
 * newline as swallowed, exactly as if the string HAD closed right there.
 * That bounds the damage to the rest of that one line: any brace hiding
 * inside the unterminated text (a stray `{` in `content: "oops {`) is
 * skipped along with it instead of being reinterpreted as a real
 * structural brace, but scanning resumes cleanly on the next line -- a
 * malformed declaration corrupts at most its own line, PROVIDED a next
 * line exists to resume on.
 *
 * R3 (dvhsweep): it does NOT exist when the unterminated string is on the
 * file's last line, or the file has no newlines at all (the minified
 * shape) -- there, "the rest of that one line" IS the rest of the file,
 * and the old code silently ran to end-of-text as if that were a closed
 * string, swallowing every real rule after it (SUPERVISOR-OPUS's
 * reproduction: `.a{content:"unterminated;height:100dvh}.b{height:100vh}`
 * came back GREEN, `.b` never seen). An enforcer that cannot parse its
 * input must say so, not guess where the string would have ended -- so
 * reaching true end-of-text without ever finding a newline or a closing
 * quote now THROWS a named parse fault instead of returning as if closed. */
function skipQuotedString(text, start) {
    const quote = text[start];
    let i = start + 1;
    while (i < text.length) {
        const ch = text[i];
        if (ch === '\\') { i += 2; continue; }
        if (ch === '\n') { return i; }
        if (ch === quote) { return i + 1; }
        i++;
    }
    throw new Error(
        'unterminated ' + quote + ' string starting at offset ' + start +
        ': no closing quote and no newline before end-of-text, so there is no line ' +
        'boundary to bound the damage to -- refusing to guess where it would have ended');
}

/* Finds the next structural `{` or `}` at or after `from`, skipping over
 * any quoted-string span so a brace inside a string value (`content:
 * "{"`, or a data-URI's `<style>.a{fill:red}</style>`) is never mistaken
 * for one that opens or closes a rule. Returns -1 if none remain. */
function nextStructuralBrace(text, from) {
    let i = from;
    while (i < text.length) {
        const ch = text[i];
        if (ch === '"' || ch === "'") { i = skipQuotedString(text, i); continue; }
        if (ch === '{' || ch === '}') { return i; }
        i++;
    }
    return -1;
}

/* The last `;` at THIS nesting level, string-aware, or -1 if there is none.
 * Used to split the text sitting before a nested block's opening brace into
 * the part that belongs to the ENCLOSING rule (its own declarations, each
 * one `;`-terminated) and the part that belongs to the CHILD (its selector
 * or at-rule prelude, which never is). That split is what keeps a child's
 * prelude -- `@media (min-height: 100vh)`, say -- out of the parent's
 * declaration text, where it would read as an offending declaration the
 * parent never made.
 *
 * It cannot raise where nextStructuralBrace did not: it only ever rescans a
 * span that scan has already crossed, so every string inside it is known to
 * close, or to meet a newline, before the span ends. */
function lastStructuralSemicolon(text) {
    let i = 0;
    let last = -1;
    while (i < text.length) {
        const ch = text[i];
        if (ch === '"' || ch === "'") { i = skipQuotedString(text, i); continue; }
        if (ch === ';') { last = i; }
        i++;
    }
    return last;
}

/* Slots are reserved on the way IN so the list stays in document order, and
 * filtered here on the way out: a pure wrapper -- children, no declarations
 * of its own -- is dropped rather than reported as an empty rule, and a
 * frame still in flight when a parse fault throws is dropped with it,
 * because its own text was never finished. A LEAF is always kept, empty body
 * and all, so the sweep's denominator counts exactly what it counted before
 * R4 plus the wrappers that genuinely do carry declarations. */
function harvestCssBlocks(blocks) {
    return blocks
        .filter((block) => block.keep)
        .map((block) => ({ header: block.header, body: block.body }));
}

/* On a thrown parse fault, whatever blocks were already fully closed BEFORE
 * the fault (e.g. an earlier, well-formed rule in the same file) are
 * attached to the error as `partialBlocks` rather than lost with the throw.
 * R3's own control depends on this: a fault later in a file must not erase
 * a genuine offender already found earlier in that same file.
 *
 * R4 (dvhsweep): leaf and wrapper used to be EXCLUSIVE -- a block whose
 * inner span held a structural brace was descended into and never pushed,
 * so a rule with its own declarations AND a nested block lost its own
 * declarations completely, and a genuine unpaired 100vh in them came back
 * GREEN. The discarded text went two ways: what sat before the child's
 * opening brace became the CHILD's header (which the offender check never
 * reads), and what sat after the last child's closing brace was dropped
 * outright when the loop found no further brace and broke. Both are closed
 * by collecting this level's own text as the walk goes -- the `;`-terminated
 * part of each between-children span, plus the whole trailing tail -- and
 * pushing it as a block of its own IN ADDITION to recursing into the
 * children, never instead of it. A block's declarations are now judged
 * whether or not it also has children, and a child's declarations still do
 * not pair the parent's (they do not on the real page either). */
function extractLeafCssBlocks(css) {
    const blocks = [];
    /* `ownerHeader` is null for the top level alone: the text between a
     * file's rules is nobody's declaration list, so the top level collects
     * children and never becomes a block itself. */
    function walk(text, ownerHeader) {
        const slot = ownerHeader === null
            ? null
            : { header: ownerHeader, body: '', keep: false };
        if (slot !== null) { blocks.push(slot); }
        let own = '';
        let children = 0;
        let pos = 0;
        while (pos < text.length) {
            const openIdx = nextStructuralBrace(text, pos);
            if (openIdx === -1 || text[openIdx] !== '{') { break; }
            const between = text.slice(pos, openIdx);
            const cut = lastStructuralSemicolon(between);
            own += between.slice(0, cut + 1);          // this rule's own declarations
            const childHeader = between.slice(cut + 1).trim();   // the child's prelude
            let depth = 1;
            let j = openIdx + 1;
            while (j < text.length && depth > 0) {
                const brace = nextStructuralBrace(text, j);
                if (brace === -1) { j = text.length; break; }
                if (text[brace] === '{') { depth++; } else { depth--; }
                j = brace + 1;
            }
            children += 1;
            walk(text.slice(openIdx + 1, j - 1), childHeader);
            pos = j;
        }
        own += text.slice(pos);                        // declarations after the last child
        if (slot !== null) {
            slot.body = own;
            slot.keep = children === 0 || own.trim() !== '';
        }
    }
    try {
        walk(css, null);
    } catch (err) {
        err.partialBlocks = harvestCssBlocks(blocks);
        throw err;
    }
    return harvestCssBlocks(blocks);
}

/* The per-file offender computation, split out from the tree walk so it can
 * be exercised directly on an in-test string (no file ever written to
 * styles/ or js/, same style as every fixture in this file) as well as on a
 * real file's content from sweepShippingCss below.
 *
 * A parse fault must not become a NEW way to hide a real offender: it is
 * recorded as its own named entry (so the sweep's "must be empty" assertion
 * goes red and names the file), and any block extracted BEFORE the fault is
 * still checked for a genuine unpaired 100vh -- fixing the quote alone is
 * never mistaken for the only problem in the file. */
function offendersForCssContent(rel, rawContent) {
    const stripped = stripCssComments(rawContent);
    let blocks;
    try {
        blocks = extractLeafCssBlocks(stripped);
    } catch (err) {
        const offenders = [rel + ' -- PARSE FAULT: ' + err.message];
        const partial = err.partialBlocks || [];
        partial.forEach((block) => {
            if (/\b100vh\b/.test(block.body) && !/\b100dvh\b/.test(block.body)) {
                const selector = block.header.split('\n').pop().trim();
                offenders.push(rel + ' -- ' + selector);
            }
        });
        return { blocks: partial, offenders };
    }
    const offenders = [];
    blocks.forEach((block) => {
        if (/\b100vh\b/.test(block.body) && !/\b100dvh\b/.test(block.body)) {
            const selector = block.header.split('\n').pop().trim();
            offenders.push(rel + ' -- ' + selector);
        }
    });
    return { blocks, offenders };
}

function sweepShippingCss() {
    const files = [];
    CSS_SWEEP_ROOTS.forEach((dir) => walkCssFiles(path.join(ROOT, dir), files));
    let totalBlocks = 0;
    const offenders = [];
    files.forEach((file) => {
        const rel = path.relative(ROOT, file).split(path.sep).join('/');
        const { blocks, offenders: fileOffenders } =
            offendersForCssContent(rel, fs.readFileSync(file, 'utf-8'));
        totalBlocks += blocks.length;
        offenders.push(...fileOffenders);
    });
    return { files, totalBlocks, offenders };
}

test('the sweep inspects the whole tree, not one file (its own denominator)', () => {
    const { files, totalBlocks } = sweepShippingCss();
    assert.ok(files.length >= CSS_SWEEP_MIN_FILES,
        'the sweep only found ' + files.length + ' CSS files under styles/ and js/ -- ' +
        'expected at least ' + CSS_SWEEP_MIN_FILES + '. A denominator this small means ' +
        'the walk itself is broken (wrong root, one file, an empty directory), not that ' +
        'the tree shrank this far. A sweep that quietly narrows to one file is exactly ' +
        'the defect this test replaces.');
    assert.ok(totalBlocks >= CSS_SWEEP_MIN_BLOCKS,
        'the sweep only found ' + totalBlocks + ' CSS rule blocks across ' + files.length +
        ' files -- expected at least ' + CSS_SWEEP_MIN_BLOCKS + '. Same failure mode as ' +
        'the file count: a denominator this small means most of the tree was never ' +
        'actually inspected.');
});

test('every shipping CSS file pairs a bare 100vh with a 100dvh companion in the same rule block', () => {
    const { offenders } = sweepShippingCss();
    assert.deepStrictEqual(offenders, [],
        'these rule blocks size themselves in 100vh with no 100dvh fallback in the same ' +
        'block. On a phone, 100vh is the LARGE viewport -- the screen as it would be with ' +
        'the address bar hidden -- so it is taller than what is visible while the bar ' +
        'shows, and a dialog or panel sized against it extends past the bottom of the ' +
        'screen:\n  ' + offenders.join('\n  '));
});

/* ---------------------------------------------------------------------------
 * extractLeafCssBlocks itself: a brace hiding inside a quoted string value.
 *
 * Found by the CQ (2026-09-16), reproduced independently by SUPERVISOR-OPUS:
 * the depth counter above treats every `{`/`}` as structural, including one
 * inside `content: "{"`. That opens a phantom nesting level, the walk never
 * returns to depth 0 inside the rule's own span, two rules merge into one
 * mis-split block, and the real `100vh` line can end up captured in that
 * block's HEADER rather than its BODY -- which the offender check above
 * never inspects. GREEN on a genuine unpaired 100vh is exactly the failure
 * shape this whole slice exists to remove.
 *
 * These fixtures call extractLeafCssBlocks DIRECTLY on an in-test string.
 * No file is ever written to styles/ or js/, nothing is deleted afterwards --
 * the guard is a permanent fixture of this file, not a planted-and-removed
 * proof that leaves nothing behind for the next person to touch this parser.
 * ------------------------------------------------------------------------ */

test('a brace inside a string AFTER the 100vh line does not hide the offender in a merged header (the silent miss)', () => {
    const css = [
        '.probe-a {',
        '    height: 100vh;',
        '    content: "{";',
        '}',
        '.probe-b {',
        '    height: 100dvh;',
        '}',
    ].join('\n');
    const blocks = extractLeafCssBlocks(css);
    assert.strictEqual(blocks.length, 2,
        'expected two separate leaf blocks, got ' + blocks.length + ': ' +
        JSON.stringify(blocks));
    assert.strictEqual(blocks[0].header, '.probe-a',
        'the two rules merged into one mis-split block: header came back as ' +
        JSON.stringify(blocks[0].header) + ' instead of ".probe-a"');
    assert.ok(/100vh/.test(blocks[0].body),
        '.probe-a\'s own bare 100vh must land in its BODY -- the offender check only ' +
        'reads body, so a 100vh trapped in the header (got body: ' +
        JSON.stringify(blocks[0].body) + ') is invisible to the sweep');
    assert.ok(!/100dvh/.test(blocks[0].body),
        '.probe-a has no 100dvh companion of its own; a 100dvh leaking in from the ' +
        'next rule would hide a real offender');
    assert.strictEqual(blocks[1] && blocks[1].header, '.probe-b',
        '.probe-b was swallowed into the first block instead of standing on its own: ' +
        JSON.stringify(blocks[1]));
});

test('a brace inside a string BEFORE the 100vh line still goes red, but must name the real selector, not the string fragment', () => {
    const css = [
        '.probe-c {',
        '    content: "{";',
        '    height: 100vh;',
        '}',
    ].join('\n');
    const blocks = extractLeafCssBlocks(css);
    assert.strictEqual(blocks.length, 1,
        'expected exactly one leaf block, got ' + blocks.length + ': ' + JSON.stringify(blocks));
    assert.strictEqual(blocks[0].header, '.probe-c',
        'the reported header is ' + JSON.stringify(blocks[0].header) + ' instead of ' +
        '".probe-c" -- a RED that names the wrong selector sends a human to the wrong line');
    assert.ok(/100vh/.test(blocks[0].body), 'the 100vh declaration went missing from the body entirely');
});

test('single quotes trigger the same phantom-brace hazard as double quotes', () => {
    const css = [
        ".probe-d {",
        "    height: 100vh;",
        "    content: '{';",
        "}",
        ".probe-e {",
        "    height: 100dvh;",
        "}",
    ].join('\n');
    const blocks = extractLeafCssBlocks(css);
    assert.strictEqual(blocks.length, 2, 'expected two blocks, got: ' + JSON.stringify(blocks));
    assert.strictEqual(blocks[0].header, '.probe-d', 'got: ' + JSON.stringify(blocks[0].header));
    assert.ok(/100vh/.test(blocks[0].body), '.probe-d\'s 100vh must be in its body');
    assert.strictEqual(blocks[1] && blocks[1].header, '.probe-e', 'got: ' + JSON.stringify(blocks[1]));
});

test('an escaped quote inside a string does not end the string early', () => {
    /* The source text this produces is: content: "a\"b{";  -- one string,
     * with a literal escaped quote in the middle, that keeps running past
     * the brace to the REAL closing quote. A scanner that does not know
     * about the backslash would think the string ends right after the `a`,
     * leaving `b{"` to be read as plain CSS -- the exact same phantom-brace
     * hazard under a different disguise. */
    const css = [
        '.probe-f {',
        '    content: "a\\"b{";',
        '    height: 100vh;',
        '}',
        '.probe-g {',
        '    height: 100dvh;',
        '}',
    ].join('\n');
    const blocks = extractLeafCssBlocks(css);
    assert.strictEqual(blocks.length, 2, 'expected two blocks, got: ' + JSON.stringify(blocks));
    assert.strictEqual(blocks[0].header, '.probe-f', 'got: ' + JSON.stringify(blocks[0].header));
    assert.ok(/100vh/.test(blocks[0].body), '.probe-f\'s 100vh must be in its body');
    assert.strictEqual(blocks[1] && blocks[1].header, '.probe-g', 'got: ' + JSON.stringify(blocks[1]));
});

test('an unterminated string does not swallow the rest of the file', () => {
    /* Decision, stated here because the dispatch requires one: a CSS string
     * cannot span a real newline (only an escaped one), so a quote with no
     * matching close before end-of-line is malformed. This parser treats
     * everything from the opening quote up to that newline as swallowed,
     * exactly as if the string had closed right there -- so the `{` hiding
     * inside "unterminated {" below is skipped along with the malformed
     * text instead of being counted as a real structural brace, and
     * scanning still resumes cleanly on the next line. The alternative
     * (keep hunting for a closing quote anywhere later in the file) would
     * let one malformed declaration merge everything after it into a
     * single block, silently, which is a worse failure than the one this
     * slice exists to close. */
    const css = [
        '.probe-h {',
        '    content: "unterminated {;',
        '    height: 100vh;',
        '}',
        '.probe-i {',
        '    height: 100dvh;',
        '}',
    ].join('\n');
    const blocks = extractLeafCssBlocks(css);
    assert.strictEqual(blocks.length, 2,
        'an unterminated string swallowed the rest of the file into one block: ' +
        JSON.stringify(blocks));
    assert.strictEqual(blocks[0].header, '.probe-h', 'got: ' + JSON.stringify(blocks[0].header));
    assert.ok(/100vh/.test(blocks[0].body), '.probe-h\'s 100vh must be in its body');
    assert.strictEqual(blocks[1] && blocks[1].header, '.probe-i', 'got: ' + JSON.stringify(blocks[1]));
    assert.ok(blocks[1] && /100dvh/.test(blocks[1].body), '.probe-i\'s 100dvh must be in its own body');
});

test('a data-URI SVG string (real-world shape) does not fracture the block it lives in', () => {
    /* background: url('data:image/svg+xml,...<style>.a{fill:red}</style>...')
     * is a real, unremarkable pattern -- an inline SVG icon with its own
     * <style> tag -- and it is why this is not an exotic edge case. */
    const css = [
        '.probe-j {',
        "    background: url('data:image/svg+xml,<svg><style>.a{fill:red}</style></svg>');",
        '    height: 100vh;',
        '    height: 100dvh;',
        '}',
        '.probe-k {',
        '    height: 100vh;',
        '}',
    ].join('\n');
    const blocks = extractLeafCssBlocks(css);
    assert.strictEqual(blocks.length, 2, 'expected two blocks, got: ' + JSON.stringify(blocks));
    assert.strictEqual(blocks[0].header, '.probe-j', 'got: ' + JSON.stringify(blocks[0].header));
    assert.ok(/100vh/.test(blocks[0].body) && /100dvh/.test(blocks[0].body),
        '.probe-j is a correctly paired rule; both declarations must stay in its own body');
    assert.strictEqual(blocks[1] && blocks[1].header, '.probe-k',
        '.probe-k was merged into the SVG-bearing rule instead of standing on its own: ' +
        JSON.stringify(blocks[1]));
    assert.ok(blocks[1] && /100vh/.test(blocks[1].body) && !/100dvh/.test(blocks[1].body),
        '.probe-k is a genuine unpaired offender; it must read that way in its own body');
});

/* ---------------------------------------------------------------------------
 * dvhsweep R3: an unterminated string that runs to end-of-text with no
 * newline to bound it.
 *
 * The fixture above, "an unterminated string does not swallow the rest of
 * the file", proves the R2 design's bound holds when a newline DOES follow
 * the malformed string: skipQuotedString stops at that newline, so only the
 * rest of that one physical line is lost. Its own comment claims this
 * "bounds the damage to the rest of that one line... never the rest of the
 * file" -- true only because a following newline is assumed to exist.
 *
 * Reproduced by SUPERVISOR-OPUS 2026-09-16, with a positive control in the
 * same session: in a MINIFIED file, "the rest of that one line" IS the rest
 * of the file, so the very same skip-to-newline logic (there is no newline
 * left to stop at, so the scan runs all the way to end-of-text) silently
 * consumes every real rule after the broken string -- including one with a
 * genuine unpaired 100vh, which came back GREEN and invisible:
 *
 *     .a{content:"unterminated;height:100dvh}.b{height:100vh}
 *     node --test tests/test_phone_shell.js -> 18/18, .b never seen
 *
 * The fix: when the hunt for a closing quote reaches true end-of-text
 * without ever finding a newline -- so there is no line boundary left to
 * bound the damage to -- extractLeafCssBlocks now THROWS a named parse
 * fault instead of guessing that the string closed at end-of-file. It never
 * recovers by guessing; a file it cannot parse is a file it says so about.
 * ------------------------------------------------------------------------ */

test('an unterminated string with no further newline raises a named parse fault, not a guess', () => {
    /* No newline anywhere after the opening quote: the exact shape that let
     * SUPERVISOR-OPUS's `.b{height:100vh}` vanish. A decoy `100dvh` sits
     * inside the swallowed text, the same trap that hid the real offender
     * in the live reproduction above. */
    const css = '.probe-l{content:"unterminated;height:100dvh}.probe-m{height:100vh}';
    assert.throws(
        () => extractLeafCssBlocks(css),
        (err) => {
            assert.ok(err instanceof Error, 'expected an Error, got ' + String(err));
            assert.ok(/unterminated/i.test(err.message),
                'the thrown error does not name the fault as an unterminated string: ' +
                JSON.stringify(err.message));
            return true;
        },
        'a string with no closing quote and no newline before end-of-text must raise, ' +
        'not silently swallow the rest of the file the way a genuine unpaired 100vh ' +
        'went invisible in the live reproduction');
});

test("a rule's own closing brace sharing the malformed string's final, newline-less line is not swallowed silently", () => {
    /* Earlier lines are ordinary and well-formed (this is NOT a fully
     * minified file); only the LAST line has no trailing newline, and the
     * malformed string on that line swallows what was meant to be its own
     * rule's closing brace, plus a whole second rule after it. A decoy
     * `100dvh` sits inside the swallowed span, same trap as above -- this
     * is the "rule whose own closing brace shares a physical line with a
     * malformed string" shape named in the dispatch, distinct from the
     * fully-minified fixture above. */
    const css = [
        '.probe-eof-a {',
        '    height: 100dvh;',
        '}',
        '.probe-eof-c { content: "unterminated;height:100dvh} .probe-eof-d { height: 100vh; }',
    ].join('\n');
    assert.throws(
        () => extractLeafCssBlocks(css),
        /unterminated/i,
        "a malformed string on the file's final, newline-less line must raise a parse " +
        "fault instead of silently absorbing the rest of the file -- including its own " +
        "rule's closing brace and a second rule's genuine unpaired 100vh -- into an " +
        "unreadable, wrongly-green blob");
});

test('a parse fault does not swallow a genuine offender found earlier in the same file, and does not stop the sweep', () => {
    /* "The control that matters this time" (dispatch): a parse fault must
     * not become a NEW way to hide a real offender. This file has a clean,
     * fully-parsed offender BEFORE the fault, and the fault itself after --
     * both must be visible, so "fix the quote" is never mistaken for the
     * whole story. No file is written to styles/ or js/; this is the same
     * direct-string style as every fixture above. */
    const rel = 'styles/zz-r3-fixture-not-a-real-file.css';
    const content = [
        '.probe-control-x { height: 100vh; }',
        '.probe-control-y { content: "unterminated;height:100dvh} .probe-control-z { height: 100vh; }',
    ].join('\n');
    const { offenders } = offendersForCssContent(rel, content);
    assert.ok(offenders.includes(rel + ' -- .probe-control-x'),
        'the genuine offender found BEFORE the parse fault must still be reported, not ' +
        'discarded because a later part of the same file could not be parsed: got ' +
        JSON.stringify(offenders));
    const faultEntry = offenders.find((o) => o.startsWith(rel) && /PARSE FAULT/.test(o));
    assert.ok(faultEntry && /unterminated/i.test(faultEntry),
        'the parse fault itself must also be named in the offenders list, so fixing the ' +
        'quote alone is never mistaken for the only problem in the file: got ' +
        JSON.stringify(offenders));

    /* And a fault caught for one (fabricated) file must not stop the real
     * tree-wide sweep from inspecting every other file. */
    const real = sweepShippingCss();
    assert.ok(real.files.length >= CSS_SWEEP_MIN_FILES,
        'the real sweep inspected only ' + real.files.length + ' files -- a fault ' +
        'caught elsewhere must never narrow the tree-wide walk');
});

/* ---------------------------------------------------------------------------
 * dvhsweep R4: a rule with declarations AND children lost its declarations.
 *
 * Found by CQ3 (2026-09-16), root-caused independently here against the
 * parser above. extractLeafCssBlocks treated a block as EITHER a leaf whose
 * declarations get checked OR a wrapper whose declarations get thrown away,
 * and the two were exclusive: if the inner span held a structural brace the
 * walk descended into it and the span itself was never pushed. So any rule
 * carrying its own declarations AND a nested block lost its own declarations
 * entirely.
 *
 * The discarded text went two different ways, and that matters because a fix
 * that only closes the first leaves the second open:
 *
 *   1. text BEFORE a child's opening brace became that CHILD's header, and
 *      the offender check reads the body only -- so the declaration was
 *      present but never inspected. (Reproduction A, native CSS nesting.)
 *   2. text AFTER the last child's closing brace was dropped outright: pos
 *      advanced past the child, the remaining tail held no further brace,
 *      and the walk loop simply broke without pushing it. The declaration
 *      was in NEITHER field. (Reproduction B, an unquoted url() with braces.)
 *
 * Measured against the pre-fix parser, both as live files under styles/ and
 * through the real tree sweep: 21/21 GREEN, exit 0, the offending file never
 * named. Each had a positive control differing by ONE thing -- delete the
 * nested block (A) / quote the url (B) -- and each control went RED naming
 * the rule, which is what proves the nesting is the discriminator and not
 * some unrelated property of the probe.
 *
 * Reproduction B matters extra: the fixture above, "a data-URI SVG string
 * (real-world shape) does not fracture the block it lives in", ships the
 * QUOTED form of this exact shape and passes. A reader takes that as
 * covering data-URI SVGs. The UNQUOTED form is equally legal CSS and failed
 * open -- a green enforcer read as proof, which is the failure this whole
 * artifact exists to prevent.
 *
 * Severity, stated honestly: the live tree has ZERO instances of either
 * shape today (measured 2026-09-16 across all 45 swept files: no line
 * starting with & under styles/ or js/, no unquoted url( containing a
 * brace). This was a LATENT hole, not a hidden live offender -- nothing was
 * broken on the human's phone because of it. It is closed because native
 * CSS nesting is ordinary modern CSS and this enforcer exists to catch the
 * offender someone adds next month.
 * ------------------------------------------------------------------------ */

const R4_FIXTURE_REL = 'styles/zz-r4-fixture-not-a-real-file.css';

test('a rule with its own declarations AND a nested block keeps its declarations (native CSS nesting)', () => {
    const content = [
        '.probe-nest {',
        '    height: 100vh;',
        '    &:hover { color: red; }',
        '}',
    ].join('\n');
    const { offenders } = offendersForCssContent(R4_FIXTURE_REL, content);
    assert.deepStrictEqual(offenders, [R4_FIXTURE_REL + ' -- .probe-nest'],
        '.probe-nest is a genuine unpaired 100vh that also happens to contain a nested ' +
        'rule. Its own declarations must be checked WHETHER OR NOT it has children -- ' +
        'treating leaf and wrapper as exclusive drops them into the child header, ' +
        'where the offender check never looks. Got: ' + JSON.stringify(offenders));
});

test('an unquoted url() containing braces does not drop the declarations that follow it', () => {
    /* url() takes an UNQUOTED token as well as a string, so this is legal
     * CSS, and the quoted twin of it is already a fixture in this file that
     * passes. The braces inside the SVG open a phantom nesting level; the
     * declarations after the url() land after that phantom child's closing
     * brace, which is the tail the walk loop used to drop on the floor. */
    const content = [
        '.probe-url {',
        '    background: url(data:image/svg+xml,<svg><style>.x{fill:red}</style></svg>);',
        '    height: 100vh;',
        '}',
    ].join('\n');
    const { offenders } = offendersForCssContent(R4_FIXTURE_REL, content);
    assert.ok(offenders.includes(R4_FIXTURE_REL + ' -- .probe-url'),
        'the bare 100vh sits AFTER the phantom brace pair the unquoted url() opens, so ' +
        'it was in neither the header nor the body of any block -- dropped entirely ' +
        'when the walk ran out of braces and broke. A fix that only rescues the header ' +
        'closes the nesting case and leaves this one open. Got: ' +
        JSON.stringify(offenders));
});

test('a rule that pairs its own 100vh AND carries a nested block is not flagged (no over-flagging)', () => {
    /* The control that stops the cure being worse than the disease: a fix
     * that flags every rule containing a nested block is not a fix. The
     * pairing lives in the wrapper's OWN declarations, and the child's
     * declarations are judged separately -- a 100dvh inside the child must
     * NOT pair the parent's 100vh, because on the real page it does not. */
    const paired = [
        '.probe-paired {',
        '    height: 100vh;',
        '    height: 100dvh;',
        '    &:hover { color: red; }',
        '}',
    ].join('\n');
    assert.deepStrictEqual(offendersForCssContent(R4_FIXTURE_REL, paired).offenders, [],
        'a correctly paired rule was flagged just for having a child');

    const childPairsParent = [
        '.probe-leak {',
        '    height: 100vh;',
        '    &:hover { height: 100dvh; }',
        '}',
    ].join('\n');
    assert.deepStrictEqual(
        offendersForCssContent(R4_FIXTURE_REL, childPairsParent).offenders,
        [R4_FIXTURE_REL + ' -- .probe-leak'],
        '.probe-leak is unpaired: the 100dvh belongs to the nested rule and does not ' +
        'apply to .probe-leak itself. A fix that pools a block with its children hides ' +
        'a real offender behind its own child.');
});

test('the at-rule recursion still reaches leaves inside @media and nested @supports', () => {
    /* The recursion this file has always relied on, asserted rather than
     * described: before R4 it was guarded only by a prose comment at the top
     * of this section, and R4 rewrites the walk that implements it. A leaf
     * inside @media is judged alone, and a bare 100vh there is flagged --
     * this sweep deliberately does NOT try to classify a media condition as
     * "can never reach a phone". */
    const media = [
        '@media (max-width: 600px) {',
        '    .probe-media { height: 100vh; }',
        '}',
    ].join('\n');
    assert.deepStrictEqual(offendersForCssContent(R4_FIXTURE_REL, media).offenders,
        [R4_FIXTURE_REL + ' -- .probe-media'],
        'a bare 100vh on a leaf inside @media is no longer reached by the walk');

    const nested = [
        '@media (max-width: 600px) {',
        '    @supports (height: 100dvh) {',
        '        .probe-supports { height: 100vh; }',
        '    }',
        '}',
    ].join('\n');
    assert.deepStrictEqual(offendersForCssContent(R4_FIXTURE_REL, nested).offenders,
        [R4_FIXTURE_REL + ' -- .probe-supports'],
        'a leaf two at-rules deep is no longer reached. Note the @supports prelude ' +
        'mentions 100dvh: that is the WRAPPER condition text, not a companion ' +
        'declaration, and it must never pair the leaf bare 100vh.');

    const wrapperOnly = [
        '@media (max-width: 600px) {',
        '    .probe-clean { height: 100vh; height: 100dvh; }',
        '}',
    ].join('\n');
    assert.deepStrictEqual(offendersForCssContent(R4_FIXTURE_REL, wrapperOnly).offenders, [],
        'an at-rule wrapper with no declarations of its own must not become an ' +
        'offender in its own right, and its correctly-paired leaf must stay green');
    /* And the hazard R4's own mechanism creates, guarded here rather than
     * left to a comment: collecting a level's own declarations means a
     * nested at-rule's PRELUDE sits in the same span as the enclosing
     * level's declarations. A prelude is a condition, not a declaration --
     * nobody wrote `height: 100vh` here -- so reading it as one would invent
     * an offender out of a correctly written stylesheet, which is the "a fix
     * that flags every nested rule is not a fix" failure. The split is the
     * last structural semicolon: a prelude is never semicolon-terminated. */
    const prelude = [
        '@media (min-width: 900px) {',
        '    @media (min-height: 100vh) {',
        '        .probe-prelude { height: 100vh; height: 100dvh; }',
        '    }',
        '}',
    ].join('\n');
    assert.deepStrictEqual(offendersForCssContent(R4_FIXTURE_REL, prelude).offenders, [],
        'a media condition that MENTIONS 100vh was read as a declaration of the level ' +
        'enclosing it. The leaf here is correctly paired and nothing in this stylesheet ' +
        'is an offender.');
});

test('a 100vh mentioned only in a CSS comment is not flagged', () => {
    /* Two known sites discuss 100vh in prose without declaring it there:
     * main.css's .ide rule (the decision-7 explanation, which ALSO carries
     * the real 100vh/100dvh pair) and phone-shell.css's shell rule (which
     * points at main.css instead of repeating the declaration, so it has NO
     * real height declaration at all). Assert both are still live before
     * asserting the sweep leaves them alone -- otherwise this is a check
     * against text that no longer exists, not a live proof (per the "prove
     * the negative as its own check, not an absence" instruction). */
    const mainBody = ideRuleBody(MAIN_CSS);
    assert.ok(/100vh/.test(mainBody) && /100dvh/.test(mainBody),
        'styles/main.css no longer discusses 100vh in the .ide rule -- this check has ' +
        'nothing live left to prove');
    assert.ok(/100vh then 100dvh/.test(SHELL_CSS),
        'js/components/phone-shell.css no longer carries its "100vh then 100dvh" ' +
        'comment -- this check has nothing live left to prove');

    const { offenders } = sweepShippingCss();
    assert.ok(!offenders.some((o) => o.startsWith('styles/main.css')),
        'the sweep flagged styles/main.css, which only discusses 100vh in a comment ' +
        'alongside its correct 100vh/100dvh pair -- the sweep is reading prose as code');
    assert.ok(!offenders.some((o) => o.startsWith('js/components/phone-shell.css')),
        'the sweep flagged js/components/phone-shell.css, which only mentions 100vh ' +
        'inside a comment -- the sweep is reading prose as code');
});


// ---------------------------------------------------------------------------
// 2. Decision 8: one zoom policy, stated, in every page a person can open.
// ---------------------------------------------------------------------------

test('the IDE states the zoom policy exactly once', () => {
    const metas = INDEX_HTML.match(/<meta\s+name="viewport"[^>]*>/g) || [];
    assert.strictEqual(metas.length, 1,
        'index.html has ' + metas.length + ' viewport metas. Two of them is a ' +
        'defect: which one wins depends on order, so the policy stops being a ' +
        'decision and becomes an accident.');
    assert.ok(metas[0].includes('content="' + ZOOM_POLICY + '"'),
        'the IDE states a different zoom policy:\n  ' + metas[0]);
});

test('the loop dashboard states the SAME zoom policy', () => {
    assert.ok(DASHBOARD_PY.includes(ZOOM_POLICY),
        'tools/cc-relay/lib/dashboard_render.py states a different zoom policy, so ' +
        'the same phone gets two behaviours from the same project.');
});

test('the zoom policy lets a person zoom IN and stops a page zooming OUT', () => {
    /* These two are the policy, not decoration: refusing pinch-zoom on a page
     * full of code is an accessibility failure, and a minimum scale below 1
     * lets a stray double-tap shrink the IDE to nothing. */
    assert.ok(/user-scalable=yes/.test(ZOOM_POLICY));
    assert.ok(/maximum-scale=([2-9]|\d\d)/.test(ZOOM_POLICY), 'maximum-scale must allow real zoom');
    assert.ok(/minimum-scale=1\b/.test(ZOOM_POLICY));
});


// ---------------------------------------------------------------------------
// 3. The desktop is untouched, structurally.
//
// The browser test proves the desktop LOOKS the same at 1280. This proves it
// cannot look different at any other desktop size either, by reading every
// selector in the slice's stylesheet.
// ---------------------------------------------------------------------------

test('the phone bar is four labeled sheets with openSheet and closeSheet', () => {
    assert.ok(SHELL_JS.includes("barButton('hr-bar-dashboard'"));
    assert.ok(SHELL_JS.includes("barButton('hr-bar-files'"));
    assert.ok(SHELL_JS.includes("barButton('hr-bar-settings'"));
    assert.ok(SHELL_JS.includes("barButton('hr-bar-model'"));
    assert.ok(!/barButton\('hr-bar-chat'/.test(SHELL_JS),
        'Chat must not be a bar item id');
    assert.ok(!/barButton\('hr-bar-viewer'/.test(SHELL_JS),
        'Viewer must not be a bar item');
    assert.ok(/function openSheet/.test(SHELL_JS) || /openSheet:/.test(SHELL_JS));
    assert.ok(/function closeSheet/.test(SHELL_JS) || /closeSheet:/.test(SHELL_JS));
    assert.ok(/SHEET_CLOSE_PX/.test(SHELL_JS));
    assert.ok(SHELL_JS.includes("mode: 'Mode'"));
    assert.ok(SHELL_JS.includes('LlmControlsSection.mount'));
});

test('the file-tap wrapper retries if openFileInEditor is not published yet', () => {
    /* evaluate() can run before the deferred editor-pane module assigns
     * window.openFileInEditor. A one-shot installFileTap then returns and
     * never runs again (state.shell is already phone), so
     * PhoneShell.__nativeOpenFileInEditor stays missing for the life of
     * the page. tests/test_phone_shell.py and test_ide_phone_sheets.py wait
     * 45s for that name and ERROR when the miss happens. */
    const afterDef = SHELL_JS.split('function installFileTap')[1] || '';
    const calls = afterDef.split('installFileTap(').length - 1;
    assert.ok(calls >= 2,
        'installFileTap is only called from evaluate(); a late '
        + 'openFileInEditor assignment is missed forever');
});

test('the file tree loads without waiting for Monaco', () => {
    /* editor-pane.js calls loadFileTree only inside the Monaco require()
     * callback. A slow or hanging CDN then leaves .file-explorer [data-path]
     * empty and the 1280 desktop wait times out -- even though the explorer
     * node is sitting in body.ide the whole time. */
    const explorer = read('js', 'components', 'file-explorer.js');
    const idx = explorer.indexOf("addEventListener('DOMContentLoaded'");
    assert.ok(idx !== -1, 'file-explorer.js has no DOMContentLoaded boot');
    const snippet = explorer.slice(idx, idx + 400);
    assert.ok(
        /loadFileTree\s*\(\s*\)/.test(snippet),
        'loadFileTree is not called from file-explorer boot; a late Monaco '
        + 'leaves .file-explorer [data-path] empty at 1280'
    );
});

test('fillSheet will not innerHTML a sheet body that holds .file-explorer', () => {
    /* closeSheet calls fillSheet(''), which does body.innerHTML = ''.
     * Files is the existing .file-explorer, CSS-rehomed, never a child of
     * #hr-sheet-body. If it ever is, that innerHTML deletes the desktop
     * tree and .file-explorer [data-path] never appears at 1280. */
    const fill = (SHELL_JS.split('function fillSheet')[1] || '').split('function fillModelSheet')[0];
    assert.ok(fill.indexOf('function') === 0 || fill.trim().indexOf('(') === 0,
        'fillSheet is gone');
    const guard = fill.indexOf("querySelector('.file-explorer')");
    const html = fill.indexOf("body.innerHTML = ''");
    assert.ok(guard !== -1 && html !== -1 && guard < html,
        'fillSheet writes innerHTML before checking for .file-explorer; '
        + 'that delete is the desktop tree at 1280');
});

test('new phone chrome is not hover-only', () => {
    const hoverHits = [];
    const rulePattern = /([^{}]+)\{[^{}]*\}/g;
    let match;
    while ((match = rulePattern.exec(PHONE_CSS)) !== null) {
        const head = match[1].replace(/\/\*[\s\S]*?\*\//g, '').trim();
        if (!head || head.startsWith('@')) { continue; }
        if (!/:hover/.test(head)) { continue; }
        if (/hr-phone-bar|hr-phone-sheet|hr-bar-/.test(head)) {
            hoverHits.push(head);
        }
    }
    assert.deepStrictEqual(hoverHits, [],
        'hover on new phone chrome:\n  ' + hoverHits.join('\n  '));
});

test('every rule in the phone stylesheets is scoped to the phone shell or to this slice', () => {
    const unscoped = [];
    const rulePattern = /([^{}]+)\{[^{}]*\}/g;
    let match;
    while ((match = rulePattern.exec(PHONE_CSS)) !== null) {
        const head = match[1]
            .replace(/\/\*[\s\S]*?\*\//g, '')   // comments
            .trim();
        if (!head || head.startsWith('@') || head.startsWith(':root')) { continue; }
        head.split(',').forEach((selector) => {
            const one = selector.trim();
            if (!one) { return; }
            const scoped = one.includes('[data-shell="phone"]');
            const ownName = /^(#hr-|\.hr-)/.test(one);
            if (!scoped && !ownName) { unscoped.push(one); }
        });
    }
    assert.deepStrictEqual(unscoped, [],
        'these selectors can reach the DESKTOP layout:\n  ' + unscoped.join('\n  '));
});

test('the shell and the pinned region register the names the rest of the IDE calls', () => {
    /* A component nobody can reach is an orphan (CLAUDE.md sec-9). These are
     * the two names index.html, the tests and each other use. */
    assert.ok(/window\.PhoneShell\s*=/.test(SHELL_JS));
    assert.ok(/window\.PinnedApproval\s*=/.test(PINNED_JS));
    assert.ok(INDEX_HTML.includes('js/components/phone-shell.js'));
    assert.ok(INDEX_HTML.includes('js/components/approval-pinned.js'));
    assert.ok(INDEX_HTML.includes('js/components/phone-shell.css'));
});

test('the sheet controls module is loaded, registered and installed', () => {
    /* phone-sheet-controls.js owns every way out of a sheet. An orphan copy
     * of it means the handle is a bare div again and nothing but the scrim
     * closes anything (CLAUDE.md sec-9). */
    assert.ok(/window\.PhoneSheetControls\s*=/.test(SHEET_CONTROLS_JS),
        'phone-sheet-controls.js registers no name');
    assert.ok(INDEX_HTML.includes('js/components/phone-sheet-controls.js'),
        'index.html does not load phone-sheet-controls.js');
    assert.ok(INDEX_HTML.includes('js/components/phone-sheet-controls.css'),
        'index.html does not load phone-sheet-controls.css -- the handle has no '
        + 'touch-action and a real drag cannot close a sheet');
    assert.ok(
        INDEX_HTML.indexOf('js/components/phone-sheet-controls.js')
            < INDEX_HTML.indexOf('js/components/phone-shell.js'),
        'the controls must be defined before the shell that installs them');
    assert.ok(/PhoneSheetControls\.install\(/.test(SHELL_JS),
        'phone-shell.js never installs the sheet controls');
    assert.ok(/PhoneSheetControls\.opened\(/.test(SHELL_JS),
        'nothing tells the controls which sheet opened, so they are announced '
        + 'as an unnamed button');
    ['hr-sheet-close', 'hr-files-sheet-close', 'hr-sheet-hint'].forEach((id) => {
        assert.ok(SHEET_CONTROLS_JS.includes(id),
            'the sheet controls no longer build #' + id);
    });
});

test('the drag surfaces own the vertical gesture and the scrollers keep it', () => {
    /* >>> THIS IS THE DECLARATION THE WHOLE SLICE IS ABOUT. <<<
     *
     * Without touch-action the browser may decide a drag down the handle was
     * the start of a scroll, take the gesture, and fire pointercancel -- which
     * disarms the close. MEASURED 2026-09-22 in real Chrome input:
     * pointercancel at +16px of an 80px drag, sheet stays open.
     *
     * tests/test_ide_phone_sheets.py proves the behaviour in a browser. This
     * proves the declaration is on the right nodes and, just as importantly,
     * is NOT on the wrong ones: put it on #hr-phone-sheet or .file-explorer
     * and it overrides every descendant, killing the body's native scrolling
     * and making the browser test's negative arm unable to restore `auto`. */
    const decls = [];
    const rulePattern = /([^{}]+)\{([^{}]*)\}/g;
    let match;
    while ((match = rulePattern.exec(PHONE_CSS)) !== null) {
        const body = match[2];
        if (!/touch-action\s*:/.test(body)) { continue; }
        const value = (body.match(/touch-action\s*:\s*([^;]+)/) || [])[1].trim();
        match[1].replace(/\/\*[\s\S]*?\*\//g, '').split(',').forEach((one) => {
            const selector = one.trim();
            if (selector) { decls.push([selector, value]); }
        });
    }

    const valueFor = (needle) => {
        const hit = decls.find(([selector]) => selector.endsWith(needle));
        return hit ? hit[1] : null;
    };

    assert.strictEqual(valueFor('#hr-sheet-handle'), 'none',
        'the sheet handle does not own the vertical gesture');
    assert.strictEqual(valueFor('#hr-files-sheet-handle'), 'none',
        'the files handle does not own the vertical gesture');
    assert.strictEqual(valueFor('#hr-sheet-title'), 'none',
        'the sheet header does not own the vertical gesture');
    assert.strictEqual(valueFor('.exp-head'), 'none',
        'the files header does not own the vertical gesture');
    assert.strictEqual(valueFor('#hr-sheet-body'), 'pan-y',
        'the sheet body has lost native scrolling');
    assert.strictEqual(valueFor('.exp-body'), 'pan-y',
        'the file tree has lost native scrolling');

    const onARoot = decls.filter(([selector]) =>
        selector.endsWith('#hr-phone-sheet') || selector.endsWith('.file-explorer'));
    assert.deepStrictEqual(onARoot, [],
        'touch-action is declared on a sheet ROOT, which overrides every '
        + 'scroller inside it:\n  ' + onARoot.map((d) => d.join(' -> ')).join('\n  '));

    decls.forEach(([selector]) => {
        assert.ok(selector.includes('[data-shell="phone"]'),
            'touch-action rule can reach the desktop: ' + selector);
    });
});

test('the handle is a control, not decoration', () => {
    /* It looked draggable and was announced to nobody: a <div aria-hidden>
     * with no role, no name and no key. */
    assert.ok(!/id:\s*'hr-sheet-handle',\s*'aria-hidden'/.test(SHELL_JS),
        'phone-shell.js is still building an aria-hidden handle');
    assert.ok(/role:\s*'button'/.test(SHEET_CONTROLS_JS), 'the handle has no role');
    assert.ok(/tabindex:\s*'0'/.test(SHEET_CONTROLS_JS), 'the handle is not a tab stop');
    assert.ok(/aria-label/.test(SHEET_CONTROLS_JS), 'the handle has no accessible name');
    assert.ok(/'Escape'/.test(SHEET_CONTROLS_JS), 'Escape does not close a sheet');
    ['#hr-sheet-handle:focus-visible', '#hr-files-sheet-handle:focus-visible']
        .forEach((selector) => {
            assert.ok(SHEET_CONTROLS_CSS.includes(selector),
                'a focusable control with no visible focus state: ' + selector);
        });
});

test('detection never reads the user agent', () => {
    /* Plan decision 1 is binding and this is the one way it gets quietly
     * broken: a user-agent sniff added later "just for iOS". */
    [['phone-shell.js', SHELL_JS], ['approval-pinned.js', PINNED_JS],
     ['phone-sheet-controls.js', SHEET_CONTROLS_JS]].forEach(([name, src]) => {
        const code = src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
        assert.ok(!/navigator\.(userAgent|userAgentData|platform|vendor)/.test(code),
            name + ' reads the user agent. Detection is the viewport (plan decision 1).');
    });
});

test('the not-text list still matches the editor pane own list (ADR-072)', () => {
    /* phone-shell.js carries a COPY of editor-pane.js's imageExts + binaryExts,
     * because those are module-local consts a classic script cannot import.
     * A copy with no enforcer is a set that drifts: a binary type added there
     * and not here gets fetched as text on a phone, and a large one is
     * rendered as 400 lines of garbage. This is the enforcer. */
    function listNamed(source, name) {
        const pattern = new RegExp(
            '(?:const|var)\\s+' + name + '\\s*=\\s*\\[([^\\]]*)\\]');
        const match = pattern.exec(source);
        assert.ok(match, 'cannot find the list ' + name + ' any more');
        return (match[1].match(/'([^']+)'/g) || []).map((s) => s.slice(1, -1));
    }
    const EDITOR_JS = read('js', 'components', 'editor-pane.js');
    const editorSide = listNamed(EDITOR_JS, 'imageExts')
        .concat(listNamed(EDITOR_JS, 'binaryExts'))
        .sort();
    const shellSide = listNamed(SHELL_JS, 'NOT_TEXT').sort();

    assert.ok(editorSide.length > 10, 'the editor lists came back suspiciously short');
    assert.deepStrictEqual(shellSide, editorSide,
        'the phone shell and the editor disagree about which files are not text.' +
        ' only in the editor: [' + editorSide.filter((e) => !shellSide.includes(e)) + ']' +
        ' only in the shell: [' + shellSide.filter((e) => !editorSide.includes(e)) + ']');
});

test('the pinned approval forwards a click and never speaks to the approve route', () => {
    /* Plan decision 3, and the one place in this slice where being wrong means
     * an action the person did not agree to. If this file ever grows a fetch
     * or learns the endpoint, it has started making the decision itself. */
    const code = PINNED_JS.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
    assert.ok(/realButton\.click\(\)/.test(code),
        'the pinned button no longer presses the real one');
    assert.ok(!/fetch\s*\(/.test(code),
        'approval-pinned.js is making its own network call');
    assert.ok(!/approve|_racAccept|_racDeny|_racResolve/.test(code),
        'approval-pinned.js knows about the approve path; it is re-implementing the decision');
});

// ---------------------------------------------------------------------------
// sheetmotion: the sheet follows the finger and slides away.
// Plan: docs/PLANS/ide-phone/
//       2026-09-22-sheetmotion-the-sheet-must-follow-the-finger-and-animate-closed.md
// The motion itself is measured frame by frame in tests/test_ide_phone_sheets.py.
// These run the DECISION -- close or spring back -- as the pure function it is.
// ---------------------------------------------------------------------------

const MOTION_JS = read('js', 'components', 'phone-sheet-motion.js');

function loadMotion() {
    const sandbox = { window: {} };
    require('vm').runInNewContext(MOTION_JS, sandbox);
    return sandbox.window.PhoneSheetMotion;
}

test('the motion module is loaded before the controls that call it', () => {
    const motion = INDEX_HTML.indexOf('js/components/phone-sheet-motion.js');
    const controls = INDEX_HTML.indexOf('js/components/phone-sheet-controls.js');
    assert.ok(motion > -1, 'index.html does not load phone-sheet-motion.js');
    assert.ok(motion < controls,
        'phone-sheet-motion.js must load before phone-sheet-controls.js, or every '
        + 'close falls back to the instant one');
    assert.ok(/window\.PhoneSheetMotion\s*=/.test(MOTION_JS), 'the motion module registers no name');
    assert.ok(/PhoneSheetMotion/.test(SHEET_CONTROLS_JS), 'the controls never use the motion module');
});

test('the distance threshold decides a slow release, unchanged at closePx', () => {
    const m = loadMotion();
    assert.strictEqual(m.shouldClose(80, 0, 80), true, 'a pull of exactly closePx closes');
    assert.strictEqual(m.shouldClose(200, 0, 80), true);
    assert.strictEqual(m.shouldClose(79, 0.2, 80), false, 'a slow pull short of closePx stays open');
    assert.strictEqual(m.shouldClose(40, 0.2, 80), false, 'the 40px fumble stays open');
    assert.strictEqual(m.shouldClose(-50, 0, 80), false, 'an upward pull never closes');
});

test('a downward flick closes short of the threshold; a tap-sized one does not', () => {
    const m = loadMotion();
    assert.strictEqual(m.FLICK_PX_PER_MS, 0.5);
    assert.strictEqual(m.shouldClose(40, 0.5, 80), true, 'a 0.5 px/ms flick closes');
    assert.strictEqual(m.shouldClose(40, 0.49, 80), false, 'just under flick speed stays open');
    assert.strictEqual(m.shouldClose(5, 3, 80), false,
        'a 5px twitch is a tap however fast; the tap path decides it, not the flick');
    assert.strictEqual(m.shouldClose(40, -2, 80), false, 'an upward flick never closes');
});

test('release velocity is read over the last 100ms, and a pause before lifting is 0', () => {
    const m = loadMotion();
    assert.strictEqual(m.VELOCITY_WINDOW_MS, 100);
    // steady 1 px/ms
    const steady = [0, 20, 40, 60, 80, 100, 120].map((t) => ({ t, y: t }));
    assert.strictEqual(m.releaseVelocity(steady), 1);
    // slow for 300ms then fast for the last 100: only the last 100 count
    const late = [{ t: 0, y: 0 }, { t: 300, y: 30 }, { t: 350, y: 60 }, { t: 400, y: 90 }];
    assert.strictEqual(m.releaseVelocity(late), 0.6);
    // moved, then held still 150ms, then lifted: not a flick
    const paused = [{ t: 0, y: 0 }, { t: 50, y: 60 }, { t: 200, y: 60 }];
    assert.strictEqual(m.releaseVelocity(paused), 0);
    assert.strictEqual(m.releaseVelocity([{ t: 0, y: 0 }]), 0);
    assert.strictEqual(m.releaseVelocity([]), 0);
    assert.strictEqual(m.releaseVelocity([{ t: 5, y: 0 }, { t: 5, y: 9 }]), 0,
        'two samples at one instant are no speed at all, never Infinity');
});

test('the backdrop fades in proportion to the drag', () => {
    const m = loadMotion();
    assert.strictEqual(m.scrimOpacity(0, 600), 1);
    assert.strictEqual(m.scrimOpacity(300, 600), 0.5);
    assert.strictEqual(m.scrimOpacity(900, 600), 0);
    assert.strictEqual(m.scrimOpacity(-40, 600), 1, 'an upward pull does not darken past rest');
    assert.strictEqual(m.scrimOpacity(100, 0), 1, 'no height measured: leave the backdrop alone');
});

test('release durations are custom properties, and reduced motion zeroes only those', () => {
    const css = SHEET_CONTROLS_CSS.replace(/\/\*[\s\S]*?\*\//g, '');
    const transitions = css.match(/transition\s*:[^;]+;/g) || [];
    const timed = transitions.filter((t) => !/transition\s*:\s*none/.test(t));
    assert.ok(timed.length >= 4, 'the closing and returning transitions are missing');
    timed.forEach((t) => {
        assert.ok(/var\(--hr-sheet-(close|return)-ms\)/.test(t),
            'a motion transition hard-codes its duration: ' + t);
    });
    const media = css.match(/@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{([\s\S]*?\}\s*)\}/);
    assert.ok(media, 'there is no reduced-motion rule for the sheet motion');
    const decls = (media[1].match(/\{([^{}]*)\}/) || [])[1].split(';')
        .map((d) => d.trim()).filter(Boolean);
    assert.deepStrictEqual(decls.sort(), ['--hr-sheet-close-ms: 0ms', '--hr-sheet-return-ms: 0ms'],
        'reduced motion must zero the release durations and nothing else -- the '
        + 'finger-follow is direct manipulation and stays on');
});
