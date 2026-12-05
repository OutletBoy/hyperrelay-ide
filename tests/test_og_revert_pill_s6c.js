// tests/test_og_revert_pill_s6c.js
//
// Track-3 S6c Task 5b -- AC6 result-render closer for the OG-Revert pill.
//
// The OG-Revert (rewind) pill is the ONLY count-bearing post-execute result
// surface (render-path census, spec 2026-06-22-track3-s6c-...-design.md). T5
// threaded the "kept M" data onto the completion event; this slice renders it
// on the pill so the user SEES "kept M" after a drift-revert (AC6 / the T7
// rewind smoke).
//
// Coverage (against the REAL js/components/og-revert-pill.js via the
// eval-strip harness pattern established in test_rebuild_revert_service_s6c.js):
//   Group 1: kept>0 -> the label carries BOTH the reverted count AND
//            "kept M", in the spec's reason-NEUTRAL voice ("left unchanged"),
//            and NEVER the preview's per-cause "you edited this" wording.
//   Group 2: kept 0 / omitted -> the label is byte-identical to the pre-S6c
//            label (no "kept" fragment) -- no-regression for the common
//            no-drift revert.
//   Group 3: data-kept-count attribute is set for the smoke selector.
//   Group 4: ASCII purity (source + this file).
//
// Run: node tests/test_og_revert_pill_s6c.js

'use strict';

const fs   = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;

function assert(condition, label) {
    if (condition) {
        _passed += 1;
        process.stdout.write('  PASS  ' + label + '\n');
    } else {
        _failed += 1;
        process.stdout.write('  FAIL  ' + label + '\n');
    }
}

// ---------------------------------------------------------------------------
// Minimal DOM shim (mirrors test_rebuild_revert_service_s6c.js)
// ---------------------------------------------------------------------------

function makeElement(tag) {
    return {
        tagName:     String(tag).toUpperCase(),
        className:   '',
        textContent: '',
        innerHTML:   '',
        _attributes: {},
        children:    [],
        parentNode:  null,
        nextSibling: null,
        setAttribute(k, v) { this._attributes[k] = String(v); },
        getAttribute(k)    {
            return Object.prototype.hasOwnProperty.call(this._attributes, k)
                ? this._attributes[k] : null;
        },
        appendChild(child) { child.parentNode = this; this.children.push(child); return child; },
        insertBefore(node, ref) {
            node.parentNode = this;
            const idx = ref ? this.children.indexOf(ref) : -1;
            if (idx < 0) this.children.push(node);
            else this.children.splice(idx, 0, node);
            return node;
        },
        removeChild(child) {
            const idx = this.children.indexOf(child);
            if (idx >= 0) this.children.splice(idx, 1);
            child.parentNode = null;
            return child;
        },
    };
}

global.window = { requestAnimationFrame: (fn) => fn() };
global.document = { createElement(tag) { return makeElement(tag); } };

// ---------------------------------------------------------------------------
// Eval-strip loader for og-revert-pill.js
// ---------------------------------------------------------------------------

const pillPath = path.join(__dirname, '..', 'js', 'components', 'og-revert-pill.js');
let   pillSrc  = fs.readFileSync(pillPath, 'utf-8');

pillSrc = pillSrc.replace(/^export\s+(const|let|var|function|class)\s+/gm, '$1 ');
pillSrc = pillSrc.replace(/^['"]use strict['"];?\s*$/m, '');
pillSrc += '\nglobal.__OGRevertPill = OGRevertPill;\n';

eval(pillSrc);

const OGRevertPill = global.__OGRevertPill;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

// The pill's visible label lives in the textContent of the
// `.og-revert-pill-text` child span.
function pillLabel(pillEl) {
    if (!pillEl || !Array.isArray(pillEl.children)) return '';
    const textSpan = pillEl.children.find(c => c.className === 'og-revert-pill-text');
    return textSpan ? textSpan.textContent : '';
}

function mountOn(opts) {
    const anchor = makeElement('div'); // detached anchor -> pill nests as child
    const handle = OGRevertPill.mount(anchor, opts);
    return handle;
}

// ---------------------------------------------------------------------------
// Group 1: kept>0 renders the reason-neutral "kept M" fragment
// ---------------------------------------------------------------------------

process.stdout.write('\nGroup 1: kept>0 -> reverted count AND neutral "kept M"\n');
{
    const handle = mountOn({ revertedCount: 2, keptCount: 1 });
    assert(handle && handle.element, '1.0 mount returns a handle with an element');

    const label = pillLabel(handle.element);
    assert(/\b2\b/.test(label),
        '1.1 label carries the reverted count (2) -- got: "' + label + '"');
    assert(/kept 1/.test(label),
        '1.2 label carries "kept 1" -- got: "' + label + '"');
    assert(/left unchanged/.test(label),
        '1.3 label carries the neutral "left unchanged" wording -- got: "' + label + '"');
    assert(!/you edited|your edits/i.test(label),
        '1.4 label NEVER carries the preview\'s per-cause "you edited" wording (reason-neutral)');

    // Exact label: base voice "Reverted - N files" + the neutral kept fragment.
    assert(label === 'Reverted - 2 files, kept 1 -- left unchanged',
        '1.5 exact label -- got: "' + label + '"');

    // Singular pluralization is preserved on the reverted noun.
    const single = pillLabel(mountOn({ revertedCount: 1, keptCount: 1 }).element);
    assert(single === 'Reverted - 1 file, kept 1 -- left unchanged',
        '1.6 singular reverted noun preserved with kept fragment -- got: "' + single + '"');
}

// ---------------------------------------------------------------------------
// Group 2: kept 0 / omitted -> byte-identical to the pre-S6c label
// ---------------------------------------------------------------------------

process.stdout.write('\nGroup 2: kept 0 / omitted -> no "kept" fragment (no-regression)\n');
{
    const zero = pillLabel(mountOn({ revertedCount: 3, keptCount: 0 }).element);
    assert(zero === 'Reverted - 3 files',
        '2.1 keptCount 0 -> byte-identical pre-S6c label -- got: "' + zero + '"');

    const omitted = pillLabel(mountOn({ revertedCount: 3 }).element);
    assert(omitted === 'Reverted - 3 files',
        '2.2 keptCount omitted -> byte-identical pre-S6c label -- got: "' + omitted + '"');

    // No "kept"/"left unchanged" leakage on the common no-drift path.
    assert(!/kept|left unchanged/.test(zero) && !/kept|left unchanged/.test(omitted),
        '2.3 no "kept"/"left unchanged" fragment when keptCount is 0/absent');

    // A non-finite keptCount is treated as 0 (advisory best-effort guard).
    const bad = pillLabel(mountOn({ revertedCount: 3, keptCount: NaN }).element);
    assert(bad === 'Reverted - 3 files',
        '2.4 non-finite keptCount guarded to 0 -- got: "' + bad + '"');
}

// ---------------------------------------------------------------------------
// Group 3: data-kept-count attribute (smoke selector)
// ---------------------------------------------------------------------------

process.stdout.write('\nGroup 3: data-kept-count attribute\n');
{
    const withKept = mountOn({ revertedCount: 2, keptCount: 1 }).element;
    assert(withKept.getAttribute('data-kept-count') === '1',
        '3.1 data-kept-count === "1" when kept>0');

    const noKept = mountOn({ revertedCount: 3, keptCount: 0 }).element;
    assert(noKept.getAttribute('data-kept-count') === '0',
        '3.2 data-kept-count === "0" on the no-drift path');

    // The pre-existing data-reverted-count contract is untouched.
    assert(withKept.getAttribute('data-reverted-count') === '2',
        '3.3 data-reverted-count contract preserved (=2)');
}

// ---------------------------------------------------------------------------
// Group 4: ASCII purity (source + this file)
// ---------------------------------------------------------------------------

process.stdout.write('\nGroup 4: ASCII purity\n');
{
    const src = fs.readFileSync(pillPath, 'utf-8');
    const naSrc = src.match(/[^\x00-\x7F]/g);
    assert(naSrc === null,
        '4.1 og-revert-pill.js is ASCII-only (found ' + (naSrc ? naSrc.length : 0) + ')');

    const self = fs.readFileSync(__filename, 'utf-8');
    const naSelf = self.match(/[^\x00-\x7F]/g);
    assert(naSelf === null,
        '4.2 this test file is ASCII-only (found ' + (naSelf ? naSelf.length : 0) + ')');
}

process.stdout.write('\n--- Results: ' + _passed + ' passed, ' + _failed + ' failed ---\n');
if (_failed > 0) process.exit(1);
