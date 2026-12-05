// tests/test_rebuild_revert_service_s6c.js
//
// Track-3 S6c Task 5 -- frontend threading + reason-neutral result line.
//
// Coverage (all against the REAL js/services/revert_service.js via the
// eval-strip harness pattern established in test_revert_service.js):
//   Group 1: PIECE 1 -- previewRewind's _affectedFilesToFileRevertRecords
//            copies will_skip / skip_reason from the backend net_action entry
//            onto the FileRevertRecord the renderer reads (both a drifted
//            entry and a clean entry).
//   Group 2: PIECE 2 -- the pure result-summary helper computes the
//            reason-NEUTRAL "Reverted N, kept M -- left unchanged" line,
//            reading the kept count from the skipped_drifted LIST (not the
//            scalar, not outcomes).
//   Group 3: PIECE 2 integration -- the shared _emitCompletion completion
//            path carries kept_count + result_summary on the revert-completed
//            event detail (driven through the card scope, which uses the
//            mockable RevertPreviewModal).
//   Group 4: ASCII purity of source + this file.
//
// Why a NEW suite rather than extending the older revert-service JS suites:
// test_revert_service.js / test_rebuild_revert_service_ai_anchor.js /
// _regenerate.js are stale against the current implementation (they predate
// the anchor_message_id / data-msg-id migration) and abort with harness
// errors before completing -- a pre-existing condition independent of S6c.
// This suite stubs openActionRevert + the file-list dynamic import so the
// previewRewind path actually runs.
//
// Run: node tests/test_rebuild_revert_service_s6c.js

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
// Minimal DOM shim (mirrors test_revert_service.js)
// ---------------------------------------------------------------------------

function makeElement(tag) {
    const el = {
        tagName:     String(tag).toUpperCase(),
        id:          '',
        className:   '',
        textContent: '',
        innerHTML:   '',
        _attributes: {},
        _listeners:  {},
        _classList:  new Set(),
        children:    [],
        parentNode:  null,
        get classList() {
            const s = this._classList;
            return {
                add:      function () { for (let i = 0; i < arguments.length; i += 1) s.add(arguments[i]); },
                remove:   function () { for (let i = 0; i < arguments.length; i += 1) s.delete(arguments[i]); },
                contains: function (x) { return s.has(x); },
                toggle:   function (x) { if (s.has(x)) s.delete(x); else s.add(x); },
            };
        },
        setAttribute(k, v) { this._attributes[k] = String(v); },
        getAttribute(k)    { return Object.prototype.hasOwnProperty.call(this._attributes, k) ? this._attributes[k] : null; },
        appendChild(child) { child.parentNode = this; this.children.push(child); return child; },
        focus() {},
    };
    return el;
}

function makeMockDocument() {
    const body = makeElement('body');
    return {
        body,
        activeElement: body,
        _docListeners:     {},
        _dispatchedEvents: [],
        createElement(tag) { return makeElement(tag); },
        getElementById()   { return null; },
        querySelector()    { return null; },
        querySelectorAll() { return []; },
        addEventListener(ev, fn) {
            if (!this._docListeners[ev]) this._docListeners[ev] = [];
            this._docListeners[ev].push(fn);
        },
        removeEventListener(ev, fn) {
            if (!this._docListeners[ev]) return;
            this._docListeners[ev] = this._docListeners[ev].filter(f => f !== fn);
        },
        dispatchEvent(ev) {
            this._dispatchedEvents.push(ev);
            const handlers = this._docListeners[ev.type] || [];
            handlers.forEach(fn => fn(ev));
            return true;
        },
    };
}

global.window = { requestAnimationFrame: (fn) => fn() };
global.CustomEvent = function CustomEvent(type, opts) {
    this.type    = type;
    this.detail  = (opts && opts.detail) || null;
    this.bubbles = !!(opts && opts.bubbles);
};

// ---------------------------------------------------------------------------
// Mock RevertPreviewModal (card / fork scope) -- mirrors the established mock.
// ---------------------------------------------------------------------------

const _modalInstances = [];

class MockRevertPreviewModal {
    constructor(opts) {
        this.opts       = opts || {};
        this.variant    = opts.variant;
        this._state     = opts.state || (opts.payload ? 'ready' : 'loading');
        this._calls     = [];
        this._destroyed = false;
        this._hidden    = false;
        _modalInstances.push(this);
    }
    mount()         { this._calls.push('mount'); }
    show()          { this._calls.push('show'); }
    hide()          { this._hidden = true; this._calls.push('hide'); }
    destroy()       { this._destroyed = true; this._calls.push('destroy'); }
    setLoading()    { this._state = 'loading'; this._calls.push('setLoading'); }
    setReady(p)     { this._state = 'ready'; this._calls.push({ setReady: p }); }
    setError(m)     { this._state = 'error'; this._calls.push({ setError: m }); }
    setConfirming() { this._state = 'confirming'; this._calls.push('setConfirming'); }
    triggerConfirm(){ if (typeof this.opts.onConfirm === 'function') this.opts.onConfirm(); }
    triggerCancel() { if (typeof this.opts.onCancel  === 'function') this.opts.onCancel();  }
}
global.MockRevertPreviewModal = MockRevertPreviewModal;

// ---------------------------------------------------------------------------
// openActionRevert stub (OG Revert / fork_and_rewind scope handle)
// ---------------------------------------------------------------------------

let _lastActionHandle = null;
global.__openActionRevert = function (opts) {
    const handle = {
        opts,
        _fileListNode: null,
        _payload:      null,
        _error:        null,
        setFileListNode(node) { this._fileListNode = node; },
        setPayload(p)         { this._payload = p; },
        setError(m)           { this._error = m; },
        setExecuting()        {},
        close()               {},
    };
    _lastActionHandle = handle;
    return handle;
};

// ---------------------------------------------------------------------------
// file-list dynamic-import stub -- captures the records the service threads in.
// ---------------------------------------------------------------------------

let _capturedFileRecords = null;
global.__importFileList = function () {
    return Promise.resolve({
        renderFileList(records /*, opts */) {
            _capturedFileRecords = records;
            return makeElement('div');
        },
        attachFileListListeners() {},
        // RevertFileList shape (regenerate path) -- unused here but present.
        RevertFileList: {
            render(records) { _capturedFileRecords = records; return makeElement('div'); },
            attach() {},
        },
    });
};
global.__importPill = function () { return Promise.resolve(null); };

// ---------------------------------------------------------------------------
// Eval-strip loader for revert_service.js
// ---------------------------------------------------------------------------

const servicePath = path.join(__dirname, '..', 'js', 'services', 'revert_service.js');
let   serviceSrc  = fs.readFileSync(servicePath, 'utf-8');

// Replace the static openActionRevert import with a binding to the stub.
serviceSrc = serviceSrc.replace(
    /^import\s*\{[\s\S]*?\}\s*from\s*['"]\.\.\/components\/revert-modal-consumer\.js['"];?\s*$/m,
    'const openActionRevert = global.__openActionRevert;'
);
// Replace the history-poller import (must run AFTER the openActionRevert
// replace so its lazy [\s\S]*? does not swallow the consumer import too).
serviceSrc = serviceSrc.replace(
    /^import\s*\{[\s\S]*?\}\s*from\s*['"]\.\.\/features\/history-poller\.js['"];?\s*$/m,
    '/* history-poller import replaced by test harness */'
);
// Redirect the dynamic component imports to deterministic stubs.
serviceSrc = serviceSrc.split("import('../components/file-list.js')").join('global.__importFileList()');
serviceSrc = serviceSrc.split("import('../components/og-revert-pill.js')").join('global.__importPill()');
serviceSrc = serviceSrc.split("import('../components/fork-rewind-warning-pill.js')").join('global.__importPill()');
// Strip ES module export keywords + the strict directive.
serviceSrc = serviceSrc.replace(/^export\s+(const|let|var|function|class)\s+/gm, '$1 ');
serviceSrc = serviceSrc.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
serviceSrc = serviceSrc.replace(/^['"]use strict['"];?\s*$/m, '');
// Inject the modal mock + history-poller stubs; expose the testable surfaces.
serviceSrc = 'const RevertPreviewModal = global.MockRevertPreviewModal;\n'
    + 'const pollHistory = function () { return Promise.resolve(); };\n'
    + 'const resetLastHistoryFingerprint = function () {};\n'
    + serviceSrc;
serviceSrc += '\nglobal.__revertService = revertService;\n';
// typeof-guard so a pre-impl source (no helper) fails the assertions
// gracefully instead of crashing the whole eval (clean per-group RED).
serviceSrc += '\nglobal.__computeRevertResultSummary = (typeof _computeRevertResultSummary !== "undefined") ? _computeRevertResultSummary : null;\n';

global._mockDocument = makeMockDocument();
global.document = global._mockDocument;

eval(serviceSrc);

const revertService              = global.__revertService;
const computeRevertResultSummary = global.__computeRevertResultSummary;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function freshDocument() {
    const doc = makeMockDocument();
    global._mockDocument = doc;
    global.document = doc;
    return doc;
}

function makeFetch(handlers) {
    return async function fetchMock(url, opts) {
        const body = (opts && opts.body) ? JSON.parse(opts.body) : {};
        for (const h of handlers) {
            if (h.match(url, body)) {
                const resp = h.response(url, body);
                return {
                    ok:     resp.ok !== false,
                    status: resp.status || 200,
                    json:   async () => resp.json,
                };
            }
        }
        return { ok: false, status: 500, json: async () => ({ ok: false, code: 'unhandled' }) };
    };
}

function ticks(n) {
    let p = Promise.resolve();
    for (let i = 0; i < n; i++) p = p.then(() => Promise.resolve());
    return p;
}

// ---------------------------------------------------------------------------
// Async test groups
// ---------------------------------------------------------------------------

async function run() {

    // -----------------------------------------------------------------------
    // Group 1: PIECE 1 -- will_skip / skip_reason threaded onto the records
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 1: previewRewind threads will_skip / skip_reason\n');
    {
        freshDocument();
        _modalInstances.length = 0;
        _capturedFileRecords = null;

        const PREVIEW_PAYLOAD = {
            ok: true,
            confirm_token: 'tok-s6c-1',
            affected_files: [
                {
                    path: 'drifted.py',
                    net_action: 'restore',
                    diff_stats: { added: 1, removed: 1 },
                    will_skip: true,
                    skip_reason: 'user_edited',
                },
                {
                    path: 'clean.py',
                    net_action: 'restore',
                    diff_stats: { added: 2, removed: 0 },
                    // no will_skip / skip_reason -> defaults
                },
                {
                    path: 'created.py',
                    net_action: 'delete',
                    diff_stats: { added: 0, removed: 0 },
                    will_skip: true,
                    skip_reason: 'binary',
                },
            ],
        };

        global.fetch = makeFetch([
            { match: (url) => url.includes('/revert/preview'),
              response: () => ({ ok: true, status: 200, json: PREVIEW_PAYLOAD }) },
        ]);

        revertService.previewRewind(0);
        await ticks(8);

        const recs = _capturedFileRecords;
        assert(Array.isArray(recs) && recs.length === 3,
            '1.1 file records produced from affected_files (3 rows)');

        const drift = (recs || []).find(r => r.path === 'drifted.py') || {};
        assert(drift.will_skip === true,
            '1.2 drifted restore row: will_skip === true (copied from entry)');
        assert(drift.skip_reason === 'user_edited',
            '1.3 drifted restore row: skip_reason === "user_edited"');

        const clean = (recs || []).find(r => r.path === 'clean.py') || {};
        assert(clean.will_skip === false,
            '1.4 clean row: will_skip defaults to false');
        assert(clean.skip_reason === null,
            '1.5 clean row: skip_reason defaults to null');

        const created = (recs || []).find(r => r.path === 'created.py') || {};
        assert(created.action === 'delete' && created.will_skip === true,
            '1.6 delete-return row also threads will_skip === true');
        assert(created.skip_reason === 'binary',
            '1.7 delete-return row threads skip_reason === "binary"');
    }

    // -----------------------------------------------------------------------
    // Group 2: PIECE 2 -- pure reason-neutral result-summary computation
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 2: _computeRevertResultSummary (reason-neutral)\n');
    {
      if (typeof computeRevertResultSummary !== 'function') {
        assert(false, '2.0 _computeRevertResultSummary helper exists (absent -> Group 2 RED)');
      } else {
        const s1 = computeRevertResultSummary({
            reverted_count: 2,
            skipped_drifted: [{ path: 'x' }],
            skipped_drifted_count: 1,
        });
        assert(s1 === 'Reverted 2, kept 1 -- left unchanged',
            '2.1 kept>0 -> "Reverted 2, kept 1 -- left unchanged" (exact)');

        const s2 = computeRevertResultSummary({
            reverted_count: 3,
            skipped_drifted: [],
        });
        assert(s2 === 'Reverted 3',
            '2.2 empty list -> "Reverted 3" (no kept clause)');

        // LIST is authoritative: a 2-element list overrides a scalar of 1.
        const s3 = computeRevertResultSummary({
            reverted_count: 4,
            skipped_drifted: [{ path: 'a' }, { path: 'b' }],
            skipped_drifted_count: 1,
        });
        assert(s3 === 'Reverted 4, kept 2 -- left unchanged',
            '2.3 LIST length wins over the scalar count (kept 2, not 1)');

        // No reason wording leaks onto the result.
        assert(!/your edits|you edited|preserved/i.test(s1),
            '2.4 result line carries NO per-cause reason wording (reason-neutral)');

        // Scalar fallback when no list present on the wire.
        const s4 = computeRevertResultSummary({ reverted_count: 5, skipped_drifted_count: 2 });
        assert(s4 === 'Reverted 5, kept 2 -- left unchanged',
            '2.5 scalar fallback used only when skipped_drifted list absent');

        // Defensive: empty / null input.
        assert(computeRevertResultSummary({}) === 'Reverted 0',
            '2.6 empty result -> "Reverted 0"');
        assert(computeRevertResultSummary(null) === 'Reverted 0',
            '2.7 null result -> "Reverted 0" (no throw)');
      }
    }

    // -----------------------------------------------------------------------
    // Group 3: PIECE 2 integration -- completion event carries the result line
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 3: revert-completed event carries kept_count + result_summary\n');
    {
        const doc = freshDocument();
        _modalInstances.length = 0;

        const EXEC = {
            ok: true,
            status: 'ok',
            reverted_count: 2,
            ide_event_id: 'evt-s6c',
            new_history_length: 7,
            skipped_drifted: [{ path: 'kept.py' }],
            skipped_drifted_count: 1,
        };
        global.fetch = makeFetch([
            { match: (url) => url.includes('preview'),
              response: () => ({ ok: true, status: 200, json: { ok: true, confirm_token: 'tok', affected_files: null } }) },
            { match: (url) => url.includes('execute'),
              response: () => ({ ok: true, status: 200, json: EXEC }) },
        ]);

        revertService.previewCardRevert('op-s6c');
        await ticks(6);
        const modal = _modalInstances[0];
        assert(modal !== undefined, '3.1 card modal constructed');
        modal.triggerConfirm();
        await ticks(8);

        const evts = doc._dispatchedEvents.filter(e => e.type === 'revert-completed');
        assert(evts.length >= 1, '3.2 revert-completed event dispatched');
        const detail = (evts[0] || {}).detail || {};
        assert(detail.reverted_count === 2, '3.3 detail.reverted_count preserved (=2)');
        assert(detail.kept_count === 1, '3.4 detail.kept_count from skipped_drifted LIST (=1)');
        assert(detail.result_summary === 'Reverted 2, kept 1 -- left unchanged',
            '3.5 detail.result_summary is the reason-neutral line');
        // Back-compat: existing detail keys still present.
        assert(detail.ide_event_id === 'evt-s6c', '3.6 detail.ide_event_id preserved');
        assert(detail.new_history_length === 7, '3.7 detail.new_history_length preserved');
    }
}

// ---------------------------------------------------------------------------
// Group 4: ASCII purity (source + this file)
// ---------------------------------------------------------------------------

function asciiChecks() {
    process.stdout.write('\nGroup 4: ASCII purity\n');
    const src = fs.readFileSync(servicePath, 'utf-8');
    const naSrc = src.match(/[^\x00-\x7F]/g);
    // One non-ASCII byte ("section" sign) pre-exists in a previewForkAndRewind
    // comment in HEAD (out of S6c scope). Guard that THIS change adds none:
    // the count must not exceed that pre-existing baseline of 1.
    assert((naSrc ? naSrc.length : 0) <= 1,
        '4.1 S6c adds no new non-ASCII bytes to revert_service.js (count ' + (naSrc ? naSrc.length : 0) + ' <= 1 pre-existing)');
    const self = fs.readFileSync(__filename, 'utf-8');
    const naSelf = self.match(/[^\x00-\x7F]/g);
    assert(naSelf === null,
        '4.2 this test file is ASCII-only (found ' + (naSelf ? naSelf.length : 0) + ')');
}

run().then(() => {
    asciiChecks();
    process.stdout.write('\n--- Results: ' + _passed + ' passed, ' + _failed + ' failed ---\n');
    if (_failed > 0) process.exit(1);
}).catch(err => {
    process.stderr.write('HARNESS ERROR: ' + err.message + '\n' + err.stack + '\n');
    process.exit(2);
});
