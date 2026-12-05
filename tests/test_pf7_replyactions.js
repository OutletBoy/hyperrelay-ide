/*
 * pf7-replyactions -- Fork and Rewind on every reply, each AI message
 * anchors at itself (plan ~2:3x PM, decision 8 final).
 *
 * Run: node --test tests/test_pf7_replyactions.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const read = (...parts) => fs.readFileSync(path.join(ROOT, ...parts), 'utf-8');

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
        setAttribute(k, v) {
            attributes[k] = String(v);
            if (k === 'data-msg-id') el.dataset.msgId = String(v);
            if (k === 'data-role') el.dataset.role = String(v);
        },
        getAttribute(k) {
            return Object.prototype.hasOwnProperty.call(attributes, k) ? attributes[k] : null;
        },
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
        focus() {
            if (global.document) global.document.activeElement = el;
        },
        click() {
            (listeners.click || []).forEach((fn) => fn({ stopPropagation() {}, preventDefault() {} }));
        },
        getBoundingClientRect() {
            return { top: 0, bottom: 24, left: 0, right: 24, width: 24, height: 24 };
        },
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
        get nextElementSibling() {
            if (!el.parentNode) return null;
            const sibs = el.parentNode.children;
            const idx = sibs.indexOf(el);
            return idx >= 0 && idx < sibs.length - 1 ? sibs[idx + 1] : null;
        },
        get nextSibling() { return el.nextElementSibling; },
    };
    if (className) attributes['class'] = className;
    return el;
}

function matches(node, sel) {
    if (sel === '.kebab-menuitem' || sel === '.chat-message' || sel === '.chat-turn'
        || sel === '.hr-msg-action' || sel === '.file-diff-card' || sel === '.streaming-cursor'
        || sel === '.chat-body' || sel === '.hr-msg-actions') {
        return node.classList && node.classList.contains(sel.slice(1));
    }
    if (sel.startsWith('.')) {
        const m = /^\.([\w-]+)(?:\[([\w-]+)="([^"]*)"\])?$/.exec(sel);
        if (!m) return false;
        const okClass = node.classList && node.classList.contains(m[1]);
        if (!okClass) return false;
        if (!m[2]) return true;
        return node.getAttribute(m[2]) === m[3];
    }
    if (sel[0] === '#') return node.getAttribute('id') === sel.slice(1);
    if (sel.indexOf('[data-action=') !== -1) {
        const want = /data-action="([^"]+)"/.exec(sel);
        return want && node.getAttribute('data-action') === want[1];
    }
    if (sel.indexOf('[data-action]') !== -1) return node.getAttribute('data-action') != null;
    if (sel.indexOf('[data-streaming="true"]') !== -1) {
        return node.getAttribute('data-streaming') === 'true';
    }
    return false;
}

function bootDom() {
    const byId = {};
    const body = makeEl('body');
    const chatHistory = makeEl('div');
    chatHistory.setAttribute('id', 'chat-history');
    byId['chat-history'] = chatHistory;
    global.window = global;
    global.requestAnimationFrame = (fn) => { fn(); return 1; };
    global.MutationObserver = function () { this.observe = () => {}; };
    global.scrollY = 0;
    global.scrollX = 0;
    global.innerHeight = 800;
    global.document = {
        body,
        readyState: 'complete',
        activeElement: null,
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
        querySelectorAll: (sel) => {
            if (sel === '.kebab-menuitem') {
                const menu = body.children.find((c) => c.classList && c.classList.contains('kebab-menu'));
                return menu ? menu.querySelectorAll(sel) : [];
            }
            if (sel === '.chat-message') return chatHistory.querySelectorAll(sel);
            return body.querySelectorAll(sel).concat(chatHistory.querySelectorAll(sel));
        },
        addEventListener: () => {},
    };
    body.appendChild = function (child) {
        child.parentNode = body;
        body.children.push(child);
        if (child.getAttribute && child.getAttribute('id')) byId[child.getAttribute('id')] = child;
        return child;
    };
    return { byId, body, chatHistory };
}

function loadRegistry() {
    eval(read('js', 'components', 'turn-revert-scope.js'));
    eval(read('js', 'components', 'message-actions-registry.js'));
}

function turn(chatHistory, role, extras) {
    extras = extras || {};
    const node = makeEl('article', 'chat-turn chat-message');
    node.setAttribute('data-role', role);
    node.setAttribute('data-msg-id', extras.id || (role + '-' + (chatHistory.children.length + 1)));
    const bodyEl = makeEl('div', 'chat-body');
    bodyEl.textContent = extras.text || 'hello';
    node.appendChild(bodyEl);
    if (extras.card) {
        const card = makeEl('div', 'file-diff-card fdc-root');
        if (extras.stale) card.setAttribute('data-fdc-stale', 'true');
        if (extras.reverted) card.setAttribute('data-fdc-state', 'reverted');
        node.appendChild(card);
    }
    if (extras.streaming) node.appendChild(makeEl('div', 'streaming-cursor'));
    chatHistory.appendChild(node);
    return node;
}

function kebabKeys(node) {
    return (window.MessageActions.kebabItemsFor(node) || []).filter((k) => k !== 'sep');
}

function renderedMenu(node) {
    return kebabKeys(node).map((key) => {
        const def = window.MessageActions.MENU_DEFS[key];
        assert.ok(def, 'kebab key ' + key + ' is not in MENU_DEFS');
        return {
            action: def.action,
            label: def.label,
            tone: def.tone || null,
        };
    });
}

const USER_MENU_BYTE_FOR_BYTE = [
    { action: 'og_revert', label: 'REVERT CHAT AND FILES', tone: 'destructive' },
    { action: 'fork', label: 'Fork', tone: null },
    { action: 'fork_and_revert', label: 'Fork and Revert', tone: 'destructive' },
    { action: 'delete_message', label: 'Delete message', tone: 'destructive' },
];

test('13(g) a user-turn menu is unchanged from today, byte for byte', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    const user = turn(chatHistory, 'user', { id: 'u1' });
    assert.deepEqual(renderedMenu(user), USER_MENU_BYTE_FOR_BYTE);
    assert.deepEqual(
        window.MessageActions.kebabItemsFor(user),
        ['og_revert', 'fork', 'fork_and_revert', 'sep', 'delete_message']
    );
});

test('8 a direct reply offers Rewind at itself and Fork from here, not Fork and rewind', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    const keys = kebabKeys(reply);
    assert.ok(keys.indexOf('rewind_reply') !== -1,
        'direct reply menu dropped Rewind to before this reply');
    assert.equal(window.MessageActions.MENU_DEFS.rewind_reply.label,
        'Rewind to before this reply');
    assert.equal(window.MessageActions.MENU_DEFS.rewind_reply.action, 'og_revert');
    assert.ok(keys.indexOf('fork_from_here') !== -1 || keys.indexOf('fork') !== -1,
        'direct reply menu dropped Fork');
    const forkKey = keys.indexOf('fork_from_here') !== -1 ? 'fork_from_here' : 'fork';
    if (forkKey === 'fork_from_here') {
        assert.equal(window.MessageActions.MENU_DEFS.fork_from_here.label, 'Fork from here');
        assert.equal(window.MessageActions.MENU_DEFS.fork_from_here.action, 'fork');
    }
    assert.equal(keys.indexOf('fork_and_revert'), -1,
        'direct reply offered Fork and rewind; decision 10 keeps that on user and handoff heads only');
    assert.ok(keys.indexOf('delete_message') !== -1, 'Delete left the More menu');
});

test('8 NEGATIVE: streaming operand -- a streaming reply offers only Stop', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const stream = turn(chatHistory, 'assistant', { id: 'a-stream', streaming: true });
    assert.deepEqual(window.MessageActions.kebabItemsFor(stream), ['stop']);
    assert.deepEqual(window.MessageActions.rowActionsFor(stream), ['stop']);
});

test('10 NEGATIVE: fork_and_revert stays on a handoff head', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'assistant', { id: 'a1' });
    const head = turn(chatHistory, 'assistant', { id: 'a2' });
    const keys = kebabKeys(head);
    assert.ok(keys.indexOf('fork_and_revert') !== -1,
        'handoff head dropped Fork and rewind');
    assert.ok(keys.indexOf('rewind_reply') !== -1 || keys.indexOf('og_revert') !== -1,
        'handoff head dropped rewind');
});

test('13(b) an orphaned reply still anchors rewind at itself', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    const orphan = turn(chatHistory, 'assistant', { id: 'orphan' });
    const keys = kebabKeys(orphan);
    assert.ok(keys.indexOf('rewind_reply') !== -1 || keys.indexOf('og_revert') !== -1,
        'orphaned reply lost rewind');
    eval(read('js', 'components', 'kebab-menu.js'));
    const called = [];
    window.revertService = {
        previewRewind(idx) { called.push(['rewind', idx]); },
        previewFork() {},
        previewForkAndRewind() {},
    };
    window.KebabMenu.activate('og_revert', orphan);
    assert.deepEqual(called, [['rewind', 0]],
        'orphaned rewind must use the reply own index, got ' + JSON.stringify(called));
});

test('8 rewind on a direct reply calls previewRewind at the REPLY index, not the user index', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    eval(read('js', 'components', 'kebab-menu.js'));
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    turn(chatHistory, 'user', { id: 'u2' });
    const called = [];
    window.revertService = {
        previewRewind(idx) { called.push(idx); },
        previewFork() {},
        previewForkAndRewind() {},
    };
    window.KebabMenu.activate('og_revert', reply);
    assert.deepEqual(called, [1],
        'direct-reply rewind must anchor at the reply (index 1), not the user (0); got ' + JSON.stringify(called));
});

test('10 Fork on a reply is previewFork at the reply own index', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    eval(read('js', 'components', 'kebab-menu.js'));
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    const called = [];
    window.revertService = {
        previewRewind() {},
        previewFork(idx) { called.push(idx); },
        previewForkAndRewind() {},
    };
    window.KebabMenu.activate('fork', reply);
    assert.deepEqual(called, [1],
        'Fork from here must use the reply index; got ' + JSON.stringify(called));
});

test('9 with no live card, row Revert is the rewind', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    const row = window.MessageActions.rowActionsFor(reply);
    assert.ok(row.indexOf('revert') !== -1, 'bare reply dropped the row Revert slot');
    assert.ok(row.indexOf('fork') !== -1, 'bare reply dropped row Fork');
    assert.equal(window.MessageActions.rowRevertActionFor(reply), 'og_revert',
        'row Revert on a bare reply must dispatch rewind, not file revert');
});

test('9 with a live file-diff card, row Revert is file-level and the menu lists both', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a-work', card: true });
    const keys = kebabKeys(reply);
    assert.ok(keys.indexOf('revert') !== -1, 'live card did not add Revert this change to the menu');
    assert.ok(keys.indexOf('rewind_reply') !== -1 || keys.indexOf('og_revert') !== -1,
        'live-card menu dropped Rewind to before this reply');
    assert.equal(window.MessageActions.rowRevertActionFor(reply), 'revert',
        'row Revert on a live card must be file-level');
});

test('9 NEGATIVE: a stale card is not live -- row Revert is rewind only', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a-stale', card: true, stale: true });
    assert.equal(window.TurnRevertScope.turnHasRevertableWork(reply), false,
        'stale card still counted as live work');
    assert.equal(kebabKeys(reply).indexOf('revert'), -1,
        'stale card still offered Revert this change');
    assert.equal(window.MessageActions.rowRevertActionFor(reply), 'og_revert');
});

test('9 NEGATIVE: an already-reverted card is not live -- row Revert is rewind only', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a-rev', card: true, reverted: true });
    assert.equal(window.TurnRevertScope.turnHasRevertableWork(reply), false);
    assert.equal(kebabKeys(reply).indexOf('revert'), -1);
    assert.equal(window.MessageActions.rowRevertActionFor(reply), 'og_revert');
});

test('13(l) Delete message stays in More only', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    const user = chatHistory.children[0];
    assert.equal(window.MessageActions.rowActionsFor(reply).indexOf('delete_message'), -1);
    assert.equal(window.MessageActions.rowActionsFor(user).indexOf('delete_message'), -1);
    assert.ok(kebabKeys(reply).indexOf('delete_message') !== -1);
    assert.ok(kebabKeys(user).indexOf('delete_message') !== -1);
});

test('12 Regenerate stays on the last AI turn via trayActionsFor, never the kebab', () => {
    loadRegistry();
    const last = window.MessageActions.trayActionsFor({
        role: 'assistant', isLastAi: true, isStreaming: false,
    });
    const mid = window.MessageActions.trayActionsFor({
        role: 'assistant', isLastAi: false, isStreaming: false,
    });
    assert.ok(last.indexOf('regenerate') !== -1, 'last AI tray dropped Regenerate');
    assert.equal(mid.indexOf('regenerate'), -1, 'mid-chat AI tray grew a Regenerate');
    const { chatHistory } = bootDom();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    assert.equal(kebabKeys(reply).indexOf('regenerate'), -1,
        'Regenerate leaked into the kebab');
});

test('13(h) phone sheet lists the same kebab actions as the desktop menu for the same turn', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    eval(read('js', 'components', 'hover-tray.js'));
    eval(read('js', 'components', 'phone-message-actions.js'));
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    const menuActions = renderedMenu(reply).map((item) => item.action);
    const sheetActions = window.MessageActions.sheetItemsFor(reply).map((item) => item.action);
    menuActions.forEach((action) => {
        assert.ok(sheetActions.indexOf(action) !== -1,
            'phone sheet dropped desktop menu action ' + action);
    });
});

test('11 laterMessageCount is measured from the DOM at call time, not cached', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    assert.equal(typeof window.MessageActions.laterMessageCount, 'function',
        'laterMessageCount helper is missing');
    assert.equal(window.MessageActions.laterMessageCount(reply), 0,
        'last reply must not report a later-message count');
    turn(chatHistory, 'user', { id: 'u2' });
    turn(chatHistory, 'assistant', { id: 'a2' });
    assert.equal(window.MessageActions.laterMessageCount(reply), 2,
        'mid-chat reply count must be the live sibling count; a cached 0 would fail this');
});

test('8+11 rewindPreviewDeclaration names which door and the later-message count', () => {
    loadRegistry();
    assert.equal(typeof window.MessageActions.rewindPreviewDeclaration, 'function',
        'rewindPreviewDeclaration helper is missing');
    const replyLast = window.MessageActions.rewindPreviewDeclaration('reply', 0);
    const replyMid = window.MessageActions.rewindPreviewDeclaration('reply', 6);
    const msgLast = window.MessageActions.rewindPreviewDeclaration('message', 0);
    const msgMid = window.MessageActions.rewindPreviewDeclaration('message', 3);
    assert.match(replyLast, /Rewind to before this reply/);
    assert.equal(/messages after it/.test(replyLast), false,
        'last-reply modal still named a later-message count');
    assert.match(replyMid, /6 messages after it/);
    assert.match(replyLast, /request stays in the chat|keeps your request/i);
    assert.match(msgLast, /Revert this message|Revert chat and files/i);
    assert.match(msgLast, /composer/i);
    assert.equal(/messages after it/.test(msgLast), false,
        'last-user-message modal still named a later-message count');
    assert.match(msgMid, /3 messages after it/);
    assert.notEqual(replyLast, msgLast,
        'reply-rewind and message-revert still share one first line');
});

test('11 NEGATIVE: laterCount operand -- a count of 1 uses the singular', () => {
    loadRegistry();
    const one = window.MessageActions.rewindPreviewDeclaration('reply', 1);
    assert.match(one, /1 message after it/);
    assert.equal(/1 messages after it/.test(one), false);
});

test('13(k) every kebab item is reachable by ArrowDown and Enter; destructive items carry the tone', () => {
    const { chatHistory, body } = bootDom();
    loadRegistry();
    eval(read('js', 'components', 'kebab-menu.js'));
    const called = [];
    window.revertService = {
        previewRewind(idx) { called.push(['rewind', idx]); },
        previewFork(idx) { called.push(['fork', idx]); },
        previewForkAndRewind(idx) { called.push(['far', idx]); },
    };
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    const anchor = makeEl('button', 'hr-msg-action');
    window.KebabMenu.open(anchor, reply);
    const menu = body.children.find((c) => c.classList && c.classList.contains('kebab-menu'));
    assert.ok(menu, 'kebab did not mount');
    const items = menu.querySelectorAll('.kebab-menuitem');
    assert.ok(items.length >= 3, 'direct-reply kebab is still Delete-only');
    items.forEach((btn) => {
        const action = btn.getAttribute('data-action');
        const def = Object.values(window.MessageActions.MENU_DEFS)
            .find((d) => d && d.action === action);
        if (def && def.tone === 'destructive') {
            assert.equal(btn.getAttribute('data-tone'), 'destructive',
                action + ' dropped the destructive tone');
        }
    });
    items[0].focus();
    const down = { key: 'ArrowDown', preventDefault() {} };
    (menu._listeners.keydown || []).forEach((fn) => fn(down));
    assert.equal(global.document.activeElement, items[1],
        'ArrowDown did not move to the next item');
    const enter = { key: 'Enter', preventDefault() {} };
    (menu._listeners.keydown || []).forEach((fn) => fn(enter));
    assert.ok(called.length > 0,
        'Enter on a focused kebab item did not activate it; got ' + JSON.stringify(called));
});

test('row Revert click on a bare reply dispatches og_revert, not file revert', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    const activated = [];
    global.window.KebabMenu = {
        activate(action, node) { activated.push([action, node && node.getAttribute('data-msg-id')]); },
        open() {},
    };
    eval(read('js', 'components', 'message-actions.js'));
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    window.MessageActions.mountTurn(reply);
    const row = reply.querySelector('.hr-msg-actions');
    assert.ok(row, 'row did not mount on a direct reply');
    const revertBtn = row.querySelector('[data-action="revert"]');
    assert.ok(revertBtn, 'row Revert button missing on a bare reply');
    assert.match(revertBtn.getAttribute('aria-label') || '', /Rewind to before this reply/);
    revertBtn.click();
    assert.deepEqual(activated, [['og_revert', 'a1']],
        'bare-reply row Revert must dispatch rewind; got ' + JSON.stringify(activated));
});

test('row Revert click on a live card dispatches file revert', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    const activated = [];
    global.window.KebabMenu = {
        activate(action, node) { activated.push([action, node && node.getAttribute('data-msg-id')]); },
        open() {},
    };
    eval(read('js', 'components', 'message-actions.js'));
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a-work', card: true });
    window.MessageActions.mountTurn(reply);
    const revertBtn = reply.querySelector('[data-action="revert"]');
    assert.ok(revertBtn, 'row Revert button missing on a live-card reply');
    assert.equal(revertBtn.getAttribute('aria-label'), 'Revert this change');
    revertBtn.click();
    assert.deepEqual(activated, [['revert', 'a-work']],
        'live-card row Revert must dispatch file revert; got ' + JSON.stringify(activated));
});
