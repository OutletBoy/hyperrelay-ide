/*
 * PF-7 ADR-072: the phone sheet is derived from the message-actions registry,
 * never a hand-copied list that can drift from desktop.
 *
 * Run: node --test tests/test_phone_message_actions.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const read = (...parts) => fs.readFileSync(path.join(ROOT, ...parts), 'utf-8');

const REG_PATH = path.join(ROOT, 'js', 'components', 'message-actions-registry.js');

test('the message-actions registry is the one list (ADR-072)', () => {
    assert.ok(fs.existsSync(REG_PATH),
        'js/components/message-actions-registry.js is missing; the phone sheet would have to copy desktop actions by hand');
    const reg = read('js', 'components', 'message-actions-registry.js');
    const kebab = read('js', 'components', 'kebab-menu.js');
    const tray = read('js', 'components', 'hover-tray.js');
    const phone = read('js', 'components', 'phone-message-actions.js');
    const index = read('index.html');
    const rowPath = path.join(ROOT, 'js', 'components', 'message-actions.js');
    assert.ok(fs.existsSync(rowPath),
        'js/components/message-actions.js is missing; both layouts would keep separate action rows');
    const row = read('js', 'components', 'message-actions.js');
    assert.match(row, /rowActionsFor/,
        'message-actions.js does not render from rowActionsFor');
    assert.match(row, /hr-msg-actions/,
        'message-actions.js does not mount the shared .hr-msg-actions row');
    assert.ok(index.includes('js/components/message-actions.js'),
        'index.html never loads the shared message-actions component');
    assert.match(row, /KebabMenu\.activate/,
        'row Fork/Revert must use the existing kebab handlers');
    assert.equal(/previewFork|create_fork|\/api\/engine-rebuild\/revert\/fork/.test(row), false,
        'message-actions.js invented new chat-forking logic');
    assert.match(reg, /rowActionsFor/, 'registry does not export rowActionsFor');
    assert.match(reg, /registerAction/,
        'registry has no registerAction; readaloud cannot add Play later');
    assert.match(reg, /ROW_ORDER/, 'registry does not name ROW_ORDER');
    assert.equal(/Play\/Stop|readAloud|read-aloud/.test(row), false,
        'message-actions.js implemented Play; that belongs to the readaloud slice');

    assert.match(reg, /MENU_DEFS/, 'registry does not name MENU_DEFS');
    assert.match(reg, /TRAY_DEFS/, 'registry does not name TRAY_DEFS');
    assert.match(reg, /sheetItemsFor/, 'registry does not export sheetItemsFor');
    assert.match(kebab, /MessageActions/, 'kebab-menu.js does not read the registry');
    assert.match(tray, /MessageActions/, 'hover-tray.js does not read the registry');
    assert.match(phone, /MessageActions/, 'phone-message-actions.js does not read the registry');
    assert.equal(/const MENU_DEFS\s*=\s*\{/.test(kebab), false,
        'kebab-menu.js still has its own MENU_DEFS object; that list will drift');
    assert.equal(/TRAY_LABELS\s*=/.test(phone), false,
        'phone-message-actions.js still has TRAY_LABELS; that list will drift');
    assert.ok(index.includes('js/components/message-actions-registry.js'),
        'index.html never loads the registry');
    const registryAt = index.indexOf('js/components/message-actions-registry.js');
    const trayAt = index.indexOf('js/components/hover-tray.js');
    const kebabAt = index.indexOf('js/components/kebab-menu.js');
    const rowAt = index.indexOf('js/components/message-actions.js');
    assert.ok(registryAt !== -1 && registryAt < trayAt && registryAt < kebabAt,
        'registry must load before hover-tray and kebab-menu');
    assert.ok(rowAt !== -1 && registryAt < rowAt,
        'registry must load before the shared message-actions row');
});

function makeEl(tag, className, attrs) {
    const listeners = {};
    const attributes = Object.assign({}, attrs || {});
    const children = [];
    const el = {
        nodeType: 1,
        nodeName: String(tag).toUpperCase(),
        tagName: String(tag).toUpperCase(),
        children,
        childNodes: children,
        parentNode: null,
        style: {},
        dataset: {},
        className: className || '',
        _listeners: listeners,
        classList: {
            contains(cls) { return (' ' + el.className + ' ').indexOf(' ' + cls + ' ') !== -1; },
            add(cls) {
                if (!this.contains(cls)) el.className = (el.className + ' ' + cls).trim();
            },
        },
        setAttribute(k, v) { attributes[k] = String(v); },
        getAttribute(k) { return Object.prototype.hasOwnProperty.call(attributes, k) ? attributes[k] : null; },
        hasAttribute(k) { return Object.prototype.hasOwnProperty.call(attributes, k); },
        removeAttribute(k) { delete attributes[k]; },
        appendChild(child) {
            child.parentNode = el;
            children.push(child);
            return child;
        },
        insertBefore(child, ref) {
            child.parentNode = el;
            const idx = children.indexOf(ref);
            if (idx === -1) children.push(child);
            else children.splice(idx, 0, child);
            return child;
        },
        remove() {
            if (!el.parentNode) return;
            const sibs = el.parentNode.children;
            const idx = sibs.indexOf(el);
            if (idx !== -1) sibs.splice(idx, 1);
            el.parentNode = null;
        },
        querySelector(sel) {
            const all = el.querySelectorAll(sel);
            return all.length ? all[0] : null;
        },
        querySelectorAll(sel) {
            const out = [];
            function walk(node) {
                (node.children || []).forEach((c) => {
                    if (matches(c, sel)) out.push(c);
                    walk(c);
                });
            }
            walk(el);
            return out;
        },
        addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
        focus() {},
        get textContent() {
            if (Object.prototype.hasOwnProperty.call(el, '_text')) return el._text;
            return children.map((c) => c.textContent || '').join('');
        },
        set textContent(v) {
            el._text = String(v == null ? '' : v);
            children.length = 0;
        },
        get previousElementSibling() {
            if (!el.parentNode) return null;
            const sibs = el.parentNode.children;
            const idx = sibs.indexOf(el);
            return idx > 0 ? sibs[idx - 1] : null;
        },
        get nextSibling() {
            if (!el.parentNode) return null;
            const sibs = el.parentNode.children;
            const idx = sibs.indexOf(el);
            return idx >= 0 && idx < sibs.length - 1 ? sibs[idx + 1] : null;
        },
    };
    if (className) attributes['class'] = className;
    return el;
}

function matches(node, sel) {
    if (sel.startsWith('.')) {
        const m = /^\.([\w-]+)(?:\[([\w-]+)="([^"]*)"\])?$/.exec(sel);
        if (!m) return false;
        const okClass = node.classList && node.classList.contains(m[1]);
        if (!okClass) return false;
        if (!m[2]) return true;
        return node.getAttribute(m[2]) === m[3];
    }
    if (sel[0] === '#') return node.getAttribute('id') === sel.slice(1);
    if (sel[0] === '[') {
        const eq = /^\[([\w-]+)="([^"]*)"\]$/.exec(sel);
        if (eq) return node.getAttribute(eq[1]) === eq[2];
        const bare = /^\[([\w-]+)\]$/.exec(sel);
        if (bare) return node.getAttribute(bare[1]) != null;
    }
    if (sel.indexOf('[data-action=') !== -1) {
        const want = /data-action="([^"]+)"/.exec(sel);
        return want && node.getAttribute('data-action') === want[1];
    }
    if (sel.indexOf('[data-action]') !== -1) return node.getAttribute('data-action') != null;
    return false;
}

function renderedRowActions(turn) {
    const row = turn && turn.querySelector('.hr-msg-actions');
    if (!row) return [];
    return row.querySelectorAll('[data-action]').map((n) => n.getAttribute('data-action'));
}

function expectedFinishedRow(turn) {
    const marked = [];
    function walk(node) {
        (node.children || []).forEach((c) => {
            if (c.getAttribute && c.getAttribute('data-streaming') === 'true') marked.push(c);
            walk(c);
        });
    }
    walk(turn);
    marked.forEach((n) => n.removeAttribute('data-streaming'));
    const ids = window.MessageActions.rowActionsFor(turn).slice();
    marked.forEach((n) => n.setAttribute('data-streaming', 'true'));
    return ids;
}

function plantTurn(hist, role, extras) {
    extras = extras || {};
    const node = makeEl('article', 'chat-turn chat-message');
    node.setAttribute('data-role', role);
    node.setAttribute('data-msg-id', extras.id || (role + '-1'));
    const rail = makeEl('div', 'chat-rail');
    if (extras.staleStreaming) rail.setAttribute('data-streaming', 'true');
    node.appendChild(rail);
    const bodyEl = makeEl('div', 'chat-body');
    bodyEl.textContent = extras.text || 'hello';
    node.appendChild(bodyEl);
    if (extras.card) node.appendChild(makeEl('div', 'file-diff-card fdc-root'));
    if (extras.streaming) node.appendChild(makeEl('div', 'streaming-cursor'));
    if (extras.wave) node.appendChild(makeEl('div', 'streaming-meta'));
    if (extras.streamingWave) node.appendChild(makeEl('div', 'streaming-wave'));
    hist.appendChild(node);
    return node;
}

test('the phone sheet renders every desktop action the registry names, per kind', () => {
    assert.ok(fs.existsSync(REG_PATH), 'registry file missing');

    const byId = {};
    const body = makeEl('body');
    const chatHistory = makeEl('div');
    chatHistory.setAttribute('id', 'chat-history');
    byId['chat-history'] = chatHistory;

    global.Node = { TEXT_NODE: 3 };
    global.window = global;
    Object.defineProperty(global, 'navigator', {
        value: { clipboard: { writeText: () => Promise.resolve() } },
        writable: true,
        configurable: true,
    });
    global.requestAnimationFrame = (fn) => { fn(); return 1; };
    global.MutationObserver = function () { this.observe = () => {}; };
    global.document = {
        body,
        readyState: 'complete',
        getElementById: (id) => byId[id] || null,
        createElement: (tag) => {
            const el = makeEl(tag);
            const origSet = el.setAttribute;
            el.setAttribute = function (k, v) {
                origSet(k, v);
                if (k === 'id') byId[v] = el;
            };
            return el;
        },
        querySelector: (sel) => {
            if (sel[0] === '#') return byId[sel.slice(1)] || null;
            return body.querySelector(sel) || chatHistory.querySelector(sel);
        },
        querySelectorAll: (sel) => body.querySelectorAll(sel).concat(chatHistory.querySelectorAll(sel)),
        addEventListener: () => {},
    };
    body.appendChild = function (child) {
        child.parentNode = body;
        body.children.push(child);
        if (child.getAttribute && child.getAttribute('id')) byId[child.getAttribute('id')] = child;
        return child;
    };

    eval(read('js', 'components', 'turn-revert-scope.js'));
    eval(read('js', 'components', 'message-actions-registry.js'));
    eval(read('js', 'components', 'hover-tray.js'));
    eval(read('js', 'components', 'kebab-menu.js'));
    eval(read('js', 'components', 'phone-message-actions.js'));

    function turn(role, extras) {
        const node = makeEl('article', 'chat-turn chat-message');
        node.setAttribute('data-role', role);
        node.setAttribute('data-msg-id', extras && extras.id || (role + '-1'));
        const bodyEl = makeEl('div', 'chat-body');
        bodyEl.textContent = (extras && extras.text) || 'hello';
        node.appendChild(bodyEl);
        if (extras && extras.card) {
            node.appendChild(makeEl('div', 'file-diff-card fdc-root'));
        }
        if (extras && extras.streaming) {
            node.appendChild(makeEl('div', 'streaming-cursor'));
        }
        chatHistory.appendChild(node);
        return node;
    }

    function expectedFor(node) {
        const ctx = window.HoverTray.classifyTurn(node, chatHistory);
        const tray = (window.MessageActions.trayActionsFor(ctx) || [])
            .filter((action) => action !== 'more');
        const kebab = (window.MessageActions.kebabItemsFor(node) || [])
            .filter((key) => key !== 'sep');
        const items = [];
        tray.forEach((action) => {
            const def = window.MessageActions.TRAY_DEFS[action];
            assert.ok(def, 'tray action ' + action + ' is not in TRAY_DEFS');
            items.push({ action: def.action, label: def.label });
        });
        kebab.forEach((key) => {
            const def = window.MessageActions.MENU_DEFS[key];
            assert.ok(def, 'kebab key ' + key + ' is not in MENU_DEFS');
            if (def.separator) return;
            items.push({ action: def.action, label: def.label });
        });
        return items;
    }

    function check(name, node) {
        const expected = expectedFor(node);
        assert.ok(expected.length > 0, name + ' produced an empty desktop set');
        const got = window.PhoneMessageActions.sheetItemsFor(node).map((item) => ({
            action: item.action,
            label: item.label,
        }));
        assert.deepEqual(got, expected, name + ' phone sheet drifted from the registry');
    }

    chatHistory.children.length = 0;
    check('user', turn('user'));
    check('assistant after user, with work (last AI)', turn('assistant', { card: true, id: 'ai-work' }));

    chatHistory.children.length = 0;
    turn('assistant', { id: 'ai-1' });
    check('handoff assistant', turn('assistant', { id: 'ai-2' }));

    chatHistory.children.length = 0;
    check('streaming assistant', turn('assistant', { streaming: true, id: 'ai-stream' }));
});

test('rowActionsFor is Copy, optional Play, Fork, Revert, More (decision 4)', () => {
    global.window = global;
    eval(read('js', 'components', 'turn-revert-scope.js'));
    eval(read('js', 'components', 'message-actions-registry.js'));
    assert.equal(typeof window.MessageActions.rowActionsFor, 'function',
        'rowActionsFor is missing from the registry');
    assert.deepEqual(window.MessageActions.ROW_ORDER,
        ['copy', 'play', 'fork', 'revert', 'more'],
        'ROW_ORDER must leave a Play slot for readaloud');
    assert.equal(window.MessageActions.ROW_DEFS.play, undefined,
        'Play is registered in ROW_DEFS; this slice must leave that slot empty');
    assert.equal(typeof window.MessageActions.registerAction, 'function',
        'registerAction is missing; readaloud cannot join this registry');

    const hist = { querySelectorAll: () => [] };
    const user = {
        getAttribute: (k) => (k === 'data-role' ? 'user' : null),
        querySelector: () => null,
        classList: { contains: (c) => c === 'chat-turn' },
        previousElementSibling: null,
    };
    const userRow = window.MessageActions.rowActionsFor(user, hist);
    assert.ok(userRow.indexOf('copy') !== -1, 'user row dropped Copy');
    assert.ok(userRow.indexOf('play') === -1, 'Play showed before readaloud registered it');
    assert.ok(userRow.indexOf('fork') !== -1, 'user row dropped Fork');
    assert.ok(userRow.indexOf('more') !== -1, 'user row dropped More');
    assert.ok(userRow.indexOf('revert') === -1, 'user row showed Revert with no revertable work');

    window.MessageActions.registerAction('play', {
        label: 'Play',
        action: 'play',
        icon: 'play',
        kind: 'read',
        roles: ['user', 'assistant'],
    });
    const after = window.MessageActions.rowActionsFor(user, hist);
    assert.ok(after.indexOf('play') !== -1, 'registerAction did not surface Play');
    assert.ok(after.indexOf('play') > after.indexOf('copy'), 'Play must sit after Copy');
    assert.ok(after.indexOf('play') < after.indexOf('fork'), 'Play must sit before Fork');

    const histEl = makeEl('div');
    const userTurn = makeEl('article', 'chat-turn');
    userTurn.setAttribute('data-role', 'user');
    histEl.appendChild(userTurn);
    const aiWork = makeEl('article', 'chat-turn');
    aiWork.setAttribute('data-role', 'assistant');
    aiWork.appendChild(makeEl('div', 'file-diff-card fdc-root'));
    histEl.appendChild(aiWork);
    const workRow = window.MessageActions.rowActionsFor(aiWork, histEl);
    assert.ok(workRow.indexOf('revert') !== -1, 'assistant with work dropped Revert');
    assert.ok(workRow.indexOf('fork') !== -1, 'direct-response assistant dropped Fork');
    assert.ok(workRow.indexOf('copy') !== -1, 'Copy disappeared on the work turn');

    const aiBare = makeEl('article', 'chat-turn');
    aiBare.setAttribute('data-role', 'assistant');
    histEl.appendChild(aiBare);
    const bareRow = window.MessageActions.rowActionsFor(aiBare, histEl);
    assert.ok(bareRow.indexOf('revert') !== -1, 'assistant without work dropped rewind Revert');
    assert.ok(bareRow.indexOf('copy') !== -1, 'Copy disappeared when Revert did');
    assert.ok(bareRow.indexOf('fork') !== -1, 'handoff assistant dropped Fork');

    const stream = makeEl('article', 'chat-turn');
    stream.setAttribute('data-role', 'assistant');
    stream.appendChild(makeEl('div', 'streaming-cursor'));
    assert.deepEqual(window.MessageActions.rowActionsFor(stream, histEl), ['stop'],
        'streaming turn must show Stop only, not the rest of the row');
});

test('the mounted row is the registry row, and Fork goes through KebabMenu (decision 7)', () => {
    const byId = {};
    const body = makeEl('body');
    const chatHistory = makeEl('div');
    chatHistory.setAttribute('id', 'chat-history');
    byId['chat-history'] = chatHistory;

    global.window = global;
    global.document = {
        body,
        readyState: 'complete',
        getElementById: (id) => byId[id] || null,
        createElement: (tag) => {
            const el = makeEl(tag);
            const origSet = el.setAttribute;
            el.setAttribute = function (k, v) {
                origSet(k, v);
                if (k === 'id') byId[v] = el;
            };
            return el;
        },
        querySelector: (sel) => (sel[0] === '#' ? byId[sel.slice(1)] || null : null),
        querySelectorAll: () => [],
        addEventListener: () => {},
    };
    global.requestAnimationFrame = (fn) => { fn(); return 1; };
    global.MutationObserver = function () { this.observe = () => {}; };
    const activated = [];
    global.window.KebabMenu = {
        activate(action, turn) { activated.push([action, turn && turn.getAttribute('data-msg-id')]); },
        open() {},
    };

    eval(read('js', 'components', 'turn-revert-scope.js'));
    eval(read('js', 'components', 'message-actions-registry.js'));
    eval(read('js', 'components', 'message-actions.js'));

    const user = makeEl('article', 'chat-turn chat-message');
    user.setAttribute('data-role', 'user');
    user.setAttribute('data-msg-id', 'user-fork');
    const bodyEl = makeEl('div', 'chat-body');
    bodyEl.textContent = 'hello';
    user.appendChild(bodyEl);
    chatHistory.appendChild(user);

    window.MessageActions.mountTurn(user);
    const row = user.querySelector('.hr-msg-actions');
    assert.ok(row, 'mountTurn did not build .hr-msg-actions');
    const got = row.querySelectorAll('[data-action]').map((n) => n.getAttribute('data-action'));
    assert.deepEqual(got, window.MessageActions.rowActionsFor(user),
        'mounted row drifted from rowActionsFor (ADR-072)');
    assert.ok(got.indexOf('fork') !== -1, 'user row has no Fork');
    assert.ok(got.indexOf('play') === -1, 'Play appeared without registerAction');

    const forkBtn = row.querySelector('[data-action="fork"]');
    assert.ok(forkBtn, 'Fork button missing');
    (forkBtn._listeners.click || []).forEach((fn) => fn({ stopPropagation() {} }));
    assert.deepEqual(activated, [['fork', 'user-fork']],
        'Fork did not dispatch through KebabMenu.activate; got %j' + JSON.stringify(activated));
});

function bootRowDom() {
    const byId = {};
    const body = makeEl('body');
    const chatHistory = makeEl('div');
    chatHistory.setAttribute('id', 'chat-history');
    byId['chat-history'] = chatHistory;
    global.window = global;
    global.document = {
        body,
        readyState: 'complete',
        getElementById: (id) => byId[id] || null,
        createElement: (tag) => {
            const el = makeEl(tag);
            const origSet = el.setAttribute;
            el.setAttribute = function (k, v) {
                origSet(k, v);
                if (k === 'id') byId[v] = el;
            };
            return el;
        },
        querySelector: (sel) => (sel[0] === '#' ? byId[sel.slice(1)] || null : null),
        querySelectorAll: () => [],
        addEventListener: () => {},
    };
    global.requestAnimationFrame = (fn) => { fn(); return 1; };
    global.MutationObserver = function () { this.observe = () => {}; };
    eval(read('js', 'components', 'turn-revert-scope.js'));
    eval(read('js', 'components', 'message-actions-registry.js'));
    eval(read('js', 'components', 'message-actions.js'));
    window.MessageActions.registerAction('play', {
        label: 'Play',
        action: 'play',
        icon: 'play',
        kind: 'read',
        roles: ['assistant'],
    });
    return chatHistory;
}

test('ADR-072: the rendered row is Copy, Play, Fork, Revert, More per kind -- not the registry list alone', () => {
    const hist = bootRowDom();
    const user = plantTurn(hist, 'user', { id: 'parity-user' });
    window.MessageActions.mountTurn(user);
    const userGot = renderedRowActions(user);
    const userWant = expectedFinishedRow(user);
    assert.ok(userWant.length > 0, 'user kind produced an empty registry set');
    assert.deepEqual(userGot, userWant,
        'user rendered buttons drifted from the registry row');
    assert.deepEqual(userGot.filter((id) => id !== 'play'), ['copy', 'fork', 'more'],
        'user row is not Copy, Fork, More; got ' + JSON.stringify(userGot));
    assert.equal(userGot.indexOf('play'), -1, 'Play rendered on a user message');

    const asst = plantTurn(hist, 'assistant', { id: 'parity-ai', card: true });
    window.MessageActions.mountTurn(asst);
    const asstGot = renderedRowActions(asst);
    const asstWant = expectedFinishedRow(asst);
    assert.deepEqual(asstGot, asstWant,
        'assistant rendered buttons drifted from the registry row');
    assert.ok(asstGot.indexOf('copy') !== -1, 'assistant row dropped Copy');
    assert.ok(asstGot.indexOf('play') !== -1, 'assistant row dropped Play');
    assert.ok(asstGot.indexOf('revert') !== -1, 'assistant with work dropped Revert');
    assert.ok(asstGot.indexOf('more') !== -1, 'assistant row dropped More');
    assert.ok(asstGot.indexOf('fork') !== -1, 'direct-response assistant dropped Fork');
});

test('a finished stream still renders the registry row (stale data-streaming leftover)', () => {
    const hist = bootRowDom();
    const asst = plantTurn(hist, 'assistant', {
        id: 'stale-stream',
        card: true,
        staleStreaming: true,
    });
    const want = expectedFinishedRow(asst);
    assert.ok(want.indexOf('copy') !== -1, 'oracle dropped Copy for a finished assistant');
    assert.ok(want.indexOf('play') !== -1, 'oracle dropped Play for a finished assistant');
    assert.ok(want.indexOf('revert') !== -1, 'oracle dropped Revert for a finished assistant');
    assert.ok(want.indexOf('more') !== -1, 'oracle dropped More for a finished assistant');
    window.MessageActions.mountTurn(asst);
    const got = renderedRowActions(asst);
    assert.deepEqual(got, want,
        'desktop leftover data-streaming hid the registry row; rendered ' + JSON.stringify(got));
});

test('a live streaming-cursor turn stays Stop-only (cursor operand)', () => {
    const hist = bootRowDom();
    const live = plantTurn(hist, 'assistant', {
        id: 'live-stream',
        staleStreaming: true,
        streaming: true,
    });
    window.MessageActions.mountTurn(live);
    assert.deepEqual(renderedRowActions(live), ['stop'],
        'live .streaming-cursor turn lost the Stop-only row');
    assert.ok(live.querySelector('[data-streaming="true"]'),
        'cleared data-streaming while .streaming-cursor was live');
});

test('a live streaming-meta turn stays Stop-only (meta operand)', () => {
    const hist = bootRowDom();
    const wave = plantTurn(hist, 'assistant', {
        id: 'live-wave',
        staleStreaming: true,
        wave: true,
    });
    window.MessageActions.mountTurn(wave);
    assert.deepEqual(renderedRowActions(wave), ['stop'],
        'live .streaming-meta turn lost the Stop-only row');
});

test('a live streaming-wave class stays Stop-only (wave-class operand)', () => {
    const hist = bootRowDom();
    const live = plantTurn(hist, 'assistant', {
        id: 'live-streaming-wave',
        staleStreaming: true,
        streamingWave: true,
    });
    window.MessageActions.mountTurn(live);
    assert.deepEqual(renderedRowActions(live), ['stop'],
        'live .streaming-wave turn lost the Stop-only row');
});

test('the 1280 rendered-row parity fails when the render path skips the registry', () => {
    const hist = bootRowDom();
    const asst = plantTurn(hist, 'assistant', {
        id: 'prefex-desktop',
        card: true,
        staleStreaming: true,
    });
    const want = expectedFinishedRow(asst);
    assert.ok(want.length > 0, 'oracle empty -- cannot prove the negative');
    const original = window.MessageActions.mountTurn;
    window.MessageActions.mountTurn = function () { /* pre-fix: desktop never mounted the shared row */ };
    window.MessageActions.mountTurn(asst);
    const got = renderedRowActions(asst);
    window.MessageActions.mountTurn = original;
    assert.notDeepEqual(got, want,
        'stubbed pre-fix render still matched the registry; the new parity test would not catch the desktop miss');
    assert.deepEqual(got, [], 'pre-fix desktop render was not an empty row');
});
