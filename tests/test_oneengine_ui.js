/*
 * oneengine-a -- the page has one engine, and no page script can reach the old one.
 *
 * Run by tests/test_oneengine_routes.py (`node --test tests/test_oneengine_ui.js`).
 * Plan: docs/PLANS/rebuild-engine/2026-10-29-oneengine-the-new-engine-is-the-only-engine.md
 *
 * Part A loads the real js/services/engine-mode.js (a classic script) in its own context per
 * "device", with a fake /api/config, for every stored value a past version could have left.
 * Part B imports the real js/services/engine_dispatcher.js and sends through it.
 * Part C is the guard: no page script names an old send route, mounts the engine badge, or sets
 * the engine to anything but the new one -- proven both ways on made-up sources.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const { pathToFileURL } = require('url');

const ROOT = path.join(__dirname, '..');
const read = (...p) => fs.readFileSync(path.join(ROOT, ...p), 'utf-8');
const modUrl = (...p) => pathToFileURL(path.join(ROOT, ...p)).href;

// ============================================================== A. the setting

const PAST_VALUES = ['stable', 'v1', 'v2', 'STABLE', ' Stable ', 'rebuild', 'garbage', '', null, undefined, 42,
    ['stable'], { engine: 'stable' }];

/** One page (desktop or phone) with its own window, running the real engine-mode.js. */
function loadDevice({ stored, server } = {}) {
    const posts = [];
    const toasts = [];
    const ctx = {
        console: { log() {}, warn() {}, error() {} },
        document: { getElementById: () => null },
        fetch: async (url, init = {}) => {
            if (init.method === 'POST') {
                posts.push({ url, body: JSON.parse(init.body) });
                return { ok: true, status: 200, json: async () => ({ status: 'saved' }) };
            }
            const cfg = server === undefined ? {} : server;
            return { ok: true, status: 200, json: async () => cfg };
        },
    };
    ctx.window = ctx;
    ctx.showToast = (msg, kind) => toasts.push({ msg, kind });
    ctx.hrSaveRefusal = async () => 'refused';
    if (stored !== undefined) ctx.aiConfig = { feature_flags: { engine_mode: stored } };
    vm.createContext(ctx);
    vm.runInContext(read('js', 'services', 'engine-mode.js'), ctx, { filename: 'engine-mode.js' });
    return { w: ctx, posts, toasts };
}

test('a fresh settings folder (no setting at all) is on the new engine', async () => {
    const d = loadDevice({ server: {} });
    assert.equal(d.w.engineMode, 'rebuild');
    await d.w.fetchEngineModeFromServer();
    d.w.loadEngineModeSettings();
    assert.equal(d.w.engineMode, 'rebuild');
});

test('the server cannot be reached at load: the page is still on the new engine', async () => {
    const d = loadDevice({});
    d.w.fetch = async () => { throw new TypeError('network'); };
    await d.w.fetchEngineModeFromServer();
    assert.equal(d.w.engineMode, 'rebuild');
});

for (const stored of PAST_VALUES) {
    test('a stored engine of ' + JSON.stringify(stored) + ' reads as the new engine (page and server copy)', async () => {
        const d = loadDevice({ stored, server: { feature_flags: { engine_mode: stored } } });
        d.w.loadEngineModeSettings();
        assert.equal(d.w.engineMode, 'rebuild');
        await d.w.fetchEngineModeFromServer();
        assert.equal(d.w.engineMode, 'rebuild');
        assert.equal(d.posts.length, 0, 'reading the setting never saves the whole config from the page');
    });
}

test('the phone and the desktop open at once with different stored settings: both are on the new engine', async () => {
    const desktop = loadDevice({ stored: 'stable', server: { feature_flags: { engine_mode: 'stable' } } });
    const phone = loadDevice({ stored: 'rebuild', server: { feature_flags: { engine_mode: 'v1' } } });
    await Promise.all([desktop.w.fetchEngineModeFromServer(), phone.w.fetchEngineModeFromServer()]);
    desktop.w.loadEngineModeSettings();
    phone.w.loadEngineModeSettings();
    assert.equal(desktop.w.engineMode, 'rebuild');
    assert.equal(phone.w.engineMode, 'rebuild');
});

test('nothing on the page can set the engine to the old one', async () => {
    const d = loadDevice({});
    for (const v of ['stable', 'v1', 'v2', 'garbage', '', null]) {
        d.w.engineMode = v;
        assert.equal(d.w.engineMode, 'rebuild', 'window.engineMode = ' + JSON.stringify(v));
    }
});

test('a stale caller of setEngineMode("stable") saves the new engine, never the old one', async () => {
    const d = loadDevice({ stored: 'stable' });
    await d.w.setEngineMode('stable');
    assert.equal(d.w.engineMode, 'rebuild');
    assert.equal(d.posts.length, 1);
    assert.equal(d.posts[0].body.feature_flags.engine_mode, 'rebuild');
});

test('negative: setEngineMode("rebuild") still saves (the control above is not a no-op)', async () => {
    const d = loadDevice({ stored: 'rebuild' });
    await d.w.setEngineMode('rebuild');
    assert.equal(d.posts.length, 1);
    assert.equal(d.posts[0].body.feature_flags.engine_mode, 'rebuild');
});

// ============================================================== B. the send

const sentTo = [];
let dispatcherMod = null;
let clientMod = null;

async function loadDispatcher() {
    if (dispatcherMod) return dispatcherMod;
    console.log = () => {};
    global.window = global;
    global.document = {
        getElementById: () => null, querySelector: () => null, querySelectorAll: () => [],
        addEventListener() {}, removeEventListener() {}, body: null,
        createElement: () => ({ style: {}, classList: { add() {}, remove() {} }, appendChild() {}, setAttribute() {} }),
    };
    global.addEventListener = () => {};
    global.localStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
    global.fetch = async (url, init = {}) => {
        sentTo.push({ url: String(url), body: init.body ? JSON.parse(init.body) : null });
        throw new TypeError('no network in this test');
    };
    clientMod = await import(modUrl('js', 'services', 'rebuild_stream_client.js'));
    dispatcherMod = await import(modUrl('js', 'services', 'engine_dispatcher.js'));
    return dispatcherMod;
}

async function sendWith(engineModeValue, options = {}) {
    const { engineDispatcher } = await loadDispatcher();
    const captured = [];
    const client = clientMod.rebuildStreamClient;
    const real = client.sendMessage;
    client.sendMessage = async (message, attachments, opts) => { captured.push({ message, opts }); };
    try {
        if (engineModeValue === '__unset__') delete global.engineMode;
        else global.engineMode = engineModeValue;
        await engineDispatcher.dispatchChatStream('hello', [], Object.assign({ chat: 'a.json' }, options), {});
    } finally {
        client.sendMessage = real;
        delete global.engineMode;
    }
    return captured;
}

for (const mode of ['__unset__', 'stable', 'v1', 'garbage', 'rebuild']) {
    test('a send with the engine ' + mode + ' goes to the new engine, stamped as the new engine', async () => {
        const sent = await sendWith(mode);
        assert.equal(sent.length, 1);
        assert.equal(sent[0].opts.engine_mode, 'rebuild');
    });
}

test('a Continue on a page that still says "stable" goes to the new engine too', async () => {
    const sent = await sendWith('stable', { continue_of: 'm1' });
    assert.equal(sent.length, 1);
    assert.equal(sent[0].opts.continue_of, 'm1');
});

test('a fresh page sends to /api/engine-rebuild/chat (the real client, the real door)', async () => {
    await loadDispatcher();
    sentTo.length = 0;
    delete global.engineMode;
    const errors = [];
    await dispatcherMod.engineDispatcher.dispatchChatStream('hello', [], { chat: 'a.json', agent_id: 'a1' },
        { onError: (e) => errors.push(e) });
    const urls = sentTo.map((c) => c.url.split('?')[0]);
    assert.ok(urls.includes('/api/engine-rebuild/chat'), 'posted to the new engine: ' + JSON.stringify(urls));
    for (const u of urls) assert.ok(!OLD_SEND_ROUTE.test(u), 'an old route was called: ' + u);
});

test('askNewEngine with no page send shows "the chat is still loading", not the old-engine words', async () => {
    const { askNewEngine } = await loadDispatcher();
    const toasts = [];
    const realSend = global.sendMessageStreaming;
    const realToast = global.showToast;
    delete global.sendMessageStreaming;
    global.showToast = (msg, kind) => toasts.push({ msg, kind });
    try {
        assert.equal(await askNewEngine('results'), 'unavailable');
    } finally {
        if (realSend === undefined) delete global.sendMessageStreaming; else global.sendMessageStreaming = realSend;
        if (realToast === undefined) delete global.showToast; else global.showToast = realToast;
    }
    assert.deepEqual(toasts, [{ msg: 'Could not send: the chat is still loading. Reload the page.', kind: 'error' }]);
});

test('negative: askNewEngine with the page send present sends and shows no toast', async () => {
    const { askNewEngine } = await loadDispatcher();
    const toasts = [];
    const sends = [];
    global.sendMessageStreaming = async (t) => { sends.push(t); };
    global.showToast = (msg) => toasts.push(msg);
    try {
        assert.equal(await askNewEngine('results'), 'sent');
    } finally {
        delete global.sendMessageStreaming;
        delete global.showToast;
    }
    assert.deepEqual(sends, ['results']);
    assert.deepEqual(toasts, []);
});

test('the dispatcher no longer knows the old engine client', () => {
    const src = read('js', 'services', 'engine_dispatcher.js');
    assert.ok(!/agent_service/.test(src));
    assert.ok(!fs.existsSync(path.join(ROOT, 'js', 'services', 'agent_service.js')), 'agent_service.js is gone');
});

// ============================================================== C. the guard

const OLD_SEND_ROUTE = /\/api\/(?:agent\/v1\/(?:chat|approve)|external_ai(?:\/stream)?|relay\/trigger(?:\/stream)?)(?![\w/-])/;
// engineMode = x / engine_mode: x / feature_flags.engine_mode = x, with x its first token.
const ENGINE_SET = /\bengine(?:Mode|_mode)\b\s*(?:=(?!=)|:)\s*('[^']*'|"[^"]*"|`[^`]*`|[\w$.[\]]+)/g;
const ALLOWED_ENGINE = /^(?:'rebuild'|"rebuild"|ONE_ENGINE)$/;

function pageFiles() {
    const out = [];
    const walk = (dir) => {
        for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
            const full = path.join(dir, ent.name);
            if (ent.isDirectory()) { if (ent.name !== 'node_modules' && ent.name !== 'vendor') walk(full); }
            else if (/\.(?:js|mjs|html)$/.test(ent.name)) out.push(full);
        }
    };
    walk(path.join(ROOT, 'js'));
    for (const f of fs.readdirSync(ROOT)) if (/\.html$/.test(f)) out.push(path.join(ROOT, f));
    return out;
}

/** What a page script must never do. Returns a list of 'file:line what' strings. */
function pageProblems(name, src) {
    const problems = [];
    const lines = src.split('\n');
    lines.forEach((line, i) => {
        const at = name + ':' + (i + 1) + ' ';
        if (OLD_SEND_ROUTE.test(line)) problems.push(at + 'names an old send route');
        if (/engine-toggle|mountEngineToggle/.test(line)) problems.push(at + 'mounts the engine badge');
        ENGINE_SET.lastIndex = 0;
        let m;
        while ((m = ENGINE_SET.exec(line))) {
            const before = line.slice(0, m.index);
            const inString = ((before.match(/'/g) || []).length % 2 === 1)
                || ((before.match(/"/g) || []).length % 2 === 1);
            if (inString) continue;   // words in a log line or a message, not an assignment
            const value = m[1].trim();
            if (!ALLOWED_ENGINE.test(value)) problems.push(at + 'sets the engine to ' + value);
        }
    });
    return problems;
}

test('guard: no page script names an old send route, mounts the badge, or sets another engine', () => {
    const files = pageFiles();
    assert.ok(files.length > 100, 'the guard read the page tree (' + files.length + ' files)');
    const problems = [];
    for (const f of files) problems.push(...pageProblems(path.relative(ROOT, f), fs.readFileSync(f, 'utf-8')));
    assert.deepEqual(problems, []);
});

test('guard negative: each thing it refuses is caught on a made-up source', () => {
    const bad = {
        "fetch('/api/agent/v1/chat', {})": 'old send route',
        "fetch('/api/agent/v1/approve', {})": 'old send route',
        "aiFetch('/api/external_ai', {})": 'old send route',
        'aiFetch("/api/external_ai/stream", {})': 'old send route',
        "aiFetch('/api/relay/trigger/stream', {})": 'old send route',
        'const u = `/api/relay/trigger`;': 'old send route',
        "window.engineMode = 'stable';": 'sets the engine',
        'engineMode = next;': 'sets the engine',
        "body: { engine_mode: 'stable' }": 'sets the engine',
        'feature_flags.engine_mode = m;': 'sets the engine',
        '<div id="engine-toggle-mount"></div>': 'badge',
        'mountEngineToggle();': 'badge',
        "const s = 'x' + (window.engineMode = 'stable');": 'sets the engine (after a closed string)',
    };
    for (const [src, what] of Object.entries(bad)) {
        const p = pageProblems('x.js', src);
        assert.equal(p.length, 1, what + ' not caught in: ' + src + ' -> ' + JSON.stringify(p));
    }
});

test('guard negative: what the page may do is not flagged', () => {
    const fine = [
        "aiFetch('/api/engine-rebuild/chat', {})",
        "fetch('/api/agent/v1/stop', {})",
        "new EventSource('/api/agent/v1/subscribe')",
        "fetch('/api/agent/v1/status?session_id=1')",
        "fetch('/api/relay/state', {})",
        "const stampedOptions = { ...options, engine_mode: ONE_ENGINE };",
        "engineMode = ONE_ENGINE;",
        "engine_mode: 'rebuild',",
        "if (window.engineMode === 'rebuild') {}",
        "const e = data.engine_mode == null;",
        " * Owns the regenerateMessage capability. Routes by window.engineMode:",
        "console.warn('[x] window.engineMode=rebuild but the service is missing');",
    ];
    for (const src of fine) assert.deepEqual(pageProblems('x.js', src), [], src);
});

// ============================================================== D. the badge

test('the engine badge is gone from the page on desktop and phone (one shell)', () => {
    assert.ok(!fs.existsSync(path.join(ROOT, 'js', 'components', 'engine-toggle.js')));
    const html = read('index.html');
    assert.ok(!/engine-toggle/.test(html), 'index.html has no badge mount or script');
    assert.ok(!/mountEngineToggle/.test(read('js', 'bootstrap.js')));
});

// ============================================================== E. every page script still parses
// oneengine-a fix round: the build left a literal line break inside a quoted string in
// js/components/tool-execution.js -- a syntax error that stopped js/app.js (which imports it) from
// loading at all, while every unit test that did not import that file stayed green. This check
// parses every file under js/ (as a module, or else as a classic script) in one child process.

const { spawnSync } = require('child_process');

/** Files under *dir* that do not parse, as 'path: message' (empty: all parse). */
function unparsable(files) {
    const code = [
        "const vm = require('vm');",
        "const files = JSON.parse(require('fs').readFileSync(0, 'utf-8'));",
        'const bad = [];',
        'for (const [file, src] of files) {',
        '    let asModule;',
        '    try { new vm.SourceTextModule(src); continue; } catch (e) { asModule = e; }   // else a classic script',
        '    try { new vm.Script(src, { filename: file }); } catch (_) { bad.push(file + ": " + asModule.message); }',
        '}',
        'process.stdout.write(JSON.stringify(bad));',
    ].join('\n');
    const run = spawnSync(process.execPath, ['--experimental-vm-modules', '--no-warnings', '-e', code],
        { input: JSON.stringify(files), encoding: 'utf-8', maxBuffer: 64 * 1024 * 1024 });
    assert.equal(run.status, 0, run.stderr);
    return JSON.parse(run.stdout);
}

function jsFiles(dir) {
    const out = [];
    for (const ent of fs.readdirSync(path.join(ROOT, dir), { withFileTypes: true })) {
        const rel = dir + '/' + ent.name;
        if (ent.isDirectory()) out.push(...jsFiles(rel));
        else if (ent.name.endsWith('.js')) out.push([rel, read(rel)]);
    }
    return out;
}

test('every page script under js/ parses (a syntax error stops the whole page loading)', () => {
    const files = jsFiles('js');
    assert.ok(files.length > 100, 'the tree was read');
    assert.deepEqual(unparsable(files), []);
});

test('the parse check fails on a quoted string broken across lines; its neighbours pass', () => {
    const broken = ['js/broken.js', "export async function f(x) {\n    await g('Results:\n\n' + x);\n}\n"];
    const module = ['js/module.js', "import { a } from './a.js';\nexport const b = 'Results:\\n\\n' + a;\n"];
    const classic = ['js/classic.js', "(function () { window.x = 'one\\ntwo'; })();\n"];
    const bad = unparsable([broken, module, classic]);
    assert.equal(bad.length, 1, JSON.stringify(bad));
    assert.match(bad[0], /^js\/broken\.js: /);
});
