/*
 * pf7-replyactions attempt 2 -- decision 14 edge-case register.
 *
 * One test per register row, plus the role-enumeration tripwire (ADR-072).
 * Run: node --test tests/test_pf7_replyactions_register.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const read = (...parts) => fs.readFileSync(path.join(ROOT, ...parts), 'utf-8');

const SERVER_CHAT_ROLES = [
    'user', 'assistant', 'system', 'tool', 'model', 'lead',
    'function', 'error', 'ide_event', 'fork_provenance',
];
const COMPACTION_FORK_REASON = 'fork from the message before the compaction instead';
const HEARTBEAT_PIN_WARNING = 'This message is pinned for Heartbeat; the pin is removed with it.';
const POSSIBLE_TIER_WARNING = 'ran commands that can change files';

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
        disabled: false,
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
        remove() {
            if (!el.parentNode) return;
            const sibs = el.parentNode.children;
            const idx = sibs.indexOf(el);
            if (idx !== -1) sibs.splice(idx, 1);
            el.parentNode = null;
        },
        appendChild(child) {
            child.parentNode = el;
            children.push(child);
            return child;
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
    };
    if (className) attributes['class'] = className;
    return el;
}

function matches(node, sel) {
    if (sel === '.kebab-menuitem' || sel === '.chat-message' || sel === '.chat-turn'
        || sel === '.hr-msg-action' || sel === '.file-diff-card' || sel === '.streaming-cursor'
        || sel === '.chat-body' || sel === '.hr-msg-actions' || sel === '.tool-approval-card'
        || sel === '.trc-card' || sel === '.kebab-menu') {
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
    if (sel.indexOf('[data-streaming="true"]') !== -1) {
        return node.getAttribute('data-streaming') === 'true';
    }
    if (sel.indexOf('[data-pending-approval="true"]') !== -1) {
        return node.getAttribute('data-pending-approval') === 'true';
    }
    if (sel.indexOf('[data-kind=') !== -1) {
        const want = /data-kind="([^"]+)"/.exec(sel);
        return want && node.getAttribute('data-kind') === want[1];
    }
    if (sel.indexOf('[data-heartbeat-pinned="true"]') !== -1) {
        return node.getAttribute('data-heartbeat-pinned') === 'true';
    }
    if (sel.indexOf('[data-tool-name=') !== -1) {
        const want = /data-tool-name="([^"]+)"/.exec(sel);
        return want && node.getAttribute('data-tool-name') === want[1];
    }
    return false;
}

function bootDom() {
    const byId = {};
    const body = makeEl('body');
    const chatHistory = makeEl('div');
    chatHistory.setAttribute('id', 'chat-history');
    byId['chat-history'] = chatHistory;
    const prompt = makeEl('div');
    prompt.setAttribute('id', 'prompt-input');
    prompt.setAttribute('contenteditable', 'true');
    prompt.setAttribute('aria-disabled', 'false');
    byId['prompt-input'] = prompt;
    const sendBtn = makeEl('button');
    sendBtn.setAttribute('id', 'send-btn');
    byId['send-btn'] = sendBtn;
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
            if (sel === '.composer') return body;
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
    body.appendChild(prompt);
    body.appendChild(sendBtn);
    return { byId, body, chatHistory, prompt };
}

function loadRegistry() {
    if (!global.window) global.window = global;
    eval(read('js', 'components', 'turn-revert-scope.js'));
    eval(read('js', 'components', 'message-actions-registry.js'));
}

function turn(chatHistory, role, extras) {
    extras = extras || {};
    const node = makeEl('article', 'chat-turn chat-message');
    node.setAttribute('data-role', role);
    node.setAttribute('data-msg-id', extras.id || (role + '-' + (chatHistory.children.length + 1)));
    if (extras.kind) node.setAttribute('data-kind', extras.kind);
    if (extras.pinned) node.setAttribute('data-heartbeat-pinned', 'true');
    if (extras.pendingApproval) node.setAttribute('data-pending-approval', 'true');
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
    if (extras.shell) {
        const trc = makeEl('div', 'trc-card');
        trc.setAttribute('data-tool-name', extras.shell);
        node.appendChild(trc);
    }
    if (extras.pendingApproval) {
        node.appendChild(makeEl('div', 'tool-approval-card'));
    }
    chatHistory.appendChild(node);
    return node;
}

function kebabKeys(node) {
    return (window.MessageActions.kebabItemsFor(node) || []).filter((k) => k !== 'sep');
}

function destructiveKeys(keys) {
    return ['rewind_reply', 'og_revert', 'fork', 'fork_from_here', 'fork_and_revert', 'revert'];
}

function assertNoDestructive(keys, label) {
    destructiveKeys().forEach((k) => {
        assert.equal(keys.indexOf(k), -1, label + ' offered destructive ' + k);
    });
}

test('14 role-enumeration: every server-written chat role is classified', () => {
    loadRegistry();
    assert.equal(typeof window.MessageActions.CLASSIFIED_ROLES, 'object',
        'CLASSIFIED_ROLES is missing from the registry (ADR-072)');
    const classified = window.MessageActions.CLASSIFIED_ROLES;
    const missing = SERVER_CHAT_ROLES.filter((role) => !Object.prototype.hasOwnProperty.call(classified, role));
    assert.deepEqual(missing, [],
        'unclassified server roles (a new role must be named before it ships): ' + missing.join(','));
});

test('14 direct reply: Copy, Play, Fork, Revert, More; rewind and fork at self', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    window.MessageActions.registerAction('play', {
        label: 'Play', action: 'play', icon: 'play', kind: 'write', roles: ['assistant'],
    });
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    assert.deepEqual(window.MessageActions.rowActionsFor(reply),
        ['copy', 'play', 'fork', 'revert', 'more']);
    const keys = kebabKeys(reply);
    assert.ok(keys.indexOf('rewind_reply') !== -1, 'direct reply dropped Rewind');
    assert.ok(keys.indexOf('fork_from_here') !== -1, 'direct reply dropped Fork from here');
    assert.ok(keys.indexOf('delete_message') !== -1, 'direct reply dropped Delete');
    assert.equal(keys.indexOf('fork_and_revert'), -1);
});

test('14 handoff turn: identical row to a direct reply; rewind anchors at itself', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    window.MessageActions.registerAction('play', {
        label: 'Play', action: 'play', icon: 'play', kind: 'write', roles: ['assistant'],
    });
    const first = turn(chatHistory, 'assistant', { id: 'a1', text: '[Team -- X] first' });
    const mid = turn(chatHistory, 'assistant', { id: 'a2', text: '[Team -- X] mid' });
    assert.deepEqual(window.MessageActions.rowActionsFor(mid),
        window.MessageActions.rowActionsFor(first).length
            ? window.MessageActions.rowActionsFor(first)
            : ['copy', 'play', 'fork', 'revert', 'more']);
    assert.ok(kebabKeys(mid).indexOf('rewind_reply') !== -1);
    eval(read('js', 'components', 'kebab-menu.js'));
    const called = [];
    window.revertService = {
        previewRewind(idx) { called.push(idx); },
        previewFork() {},
        previewForkAndRewind() {},
    };
    window.KebabMenu.activate('og_revert', mid);
    assert.deepEqual(called, [1], 'handoff rewind must anchor at itself, got ' + JSON.stringify(called));
});

test('14 orphan reply: identical; rewind anchors at itself', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    const orphan = turn(chatHistory, 'assistant', { id: 'orphan' });
    assert.ok(kebabKeys(orphan).indexOf('rewind_reply') !== -1);
    assert.ok(window.MessageActions.rowActionsFor(orphan).indexOf('fork') !== -1);
    eval(read('js', 'components', 'kebab-menu.js'));
    const called = [];
    window.revertService = {
        previewRewind(idx) { called.push(idx); },
        previewFork() {},
        previewForkAndRewind() {},
    };
    window.KebabMenu.activate('og_revert', orphan);
    assert.deepEqual(called, [0]);
});

test('14 streaming turn: Stop only in the row and the menu; others hidden not disabled', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const stream = turn(chatHistory, 'assistant', { id: 'a-stream', streaming: true });
    assert.deepEqual(window.MessageActions.kebabItemsFor(stream), ['stop']);
    assert.deepEqual(window.MessageActions.rowActionsFor(stream), ['stop']);
    eval(read('js', 'components', 'message-actions.js'));
    window.MessageActions.mountTurn(stream);
    const row = stream.querySelector('.hr-msg-actions');
    assert.ok(row, 'streaming row did not mount Stop');
    const buttons = row.querySelectorAll('.hr-msg-action');
    assert.equal(buttons.length, 1);
    assert.equal(buttons[0].getAttribute('data-action'), 'stop');
    assert.equal(buttons[0].disabled, false, 'Stop was disabled instead of other actions being hidden');
});

test('14 error record and system notice: Copy and Delete only', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    const err = turn(chatHistory, 'error', { id: 'e1' });
    const notice = turn(chatHistory, 'system', { id: 's1' });
    [err, notice].forEach((node) => {
        const keys = kebabKeys(node);
        assert.deepEqual(keys.filter((k) => k !== 'copy'), ['delete_message'],
            node.getAttribute('data-role') + ' kebab must be Delete only besides Copy, got ' + JSON.stringify(keys));
        assertNoDestructive(keys, node.getAttribute('data-role'));
        const row = window.MessageActions.rowActionsFor(node);
        assert.ok(row.indexOf('copy') !== -1, 'notice dropped Copy');
        assert.equal(row.indexOf('fork'), -1);
        assert.equal(row.indexOf('revert'), -1);
        assert.equal(row.indexOf('play'), -1);
    });
});

test('14 NEGATIVE: error operand -- an assistant reply still offers rewind', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    assert.ok(kebabKeys(reply).indexOf('rewind_reply') !== -1);
});

test('14 tool and function records: Copy only; revert lives on the file-diff card', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    const tool = turn(chatHistory, 'tool', { id: 't1' });
    const fn = turn(chatHistory, 'function', { id: 'f1' });
    [tool, fn].forEach((node) => {
        assert.deepEqual(window.MessageActions.rowActionsFor(node), ['copy']);
        const keys = kebabKeys(node);
        assert.deepEqual(keys, [], 'tool kebab must be empty (Copy is on the row), got ' + JSON.stringify(keys));
        assertNoDestructive(keys, node.getAttribute('data-role'));
    });
});

test('14 compaction summary: Copy and Rewind; Fork refused with the documented reason', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    const summary = turn(chatHistory, 'assistant', { id: 'c4', kind: 'compaction' });
    const row = window.MessageActions.rowActionsFor(summary);
    assert.ok(row.indexOf('copy') !== -1);
    assert.ok(row.indexOf('revert') !== -1, 'compaction summary dropped Rewind');
    assert.equal(row.indexOf('fork'), -1, 'compaction summary offered Fork on the row');
    const keys = kebabKeys(summary);
    assert.ok(keys.indexOf('rewind_reply') !== -1);
    assert.equal(keys.indexOf('fork_from_here'), -1);
    assert.equal(keys.indexOf('fork'), -1);
    assert.equal(typeof window.MessageActions.forkRefusalReason, 'function',
        'forkRefusalReason is missing');
    assert.equal(window.MessageActions.forkRefusalReason(summary), COMPACTION_FORK_REASON);
});

test('14 NEGATIVE: compaction kind operand -- a normal reply still offers Fork', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    assert.ok(kebabKeys(reply).indexOf('fork_from_here') !== -1);
    assert.equal(window.MessageActions.forkRefusalReason(reply), null);
});

test('14 ide_event and fork_provenance: never rendered as turns', () => {
    loadRegistry();
    assert.equal(typeof window.MessageActions.shouldRenderAsTurn, 'function',
        'shouldRenderAsTurn is missing');
    assert.equal(window.MessageActions.shouldRenderAsTurn('ide_event'), false);
    assert.equal(window.MessageActions.shouldRenderAsTurn('fork_provenance'), false);
    assert.equal(window.MessageActions.shouldRenderAsTurn('assistant'), true);
    assert.equal(window.MessageActions.shouldRenderAsTurn('user'), true);
    // pollhistmono (2026-09-25): the renderer sits behind the entry file.
    const poll = read('js', 'components', 'poll-history.js')
        + read('js', 'components', 'poll-history', 'render.js');
    assert.match(poll, /role === ['"]ide_event['"]/,
        'poll-history.js still renders ide_event rows as turns');
    assert.match(poll, /role === ['"]fork_provenance['"]/,
        'poll-history.js still renders fork_provenance rows as turns');
});

test('14 live file-diff card: row Revert is file-level; stale card is rewind only', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const live = turn(chatHistory, 'assistant', { id: 'a-work', card: true });
    const stale = turn(chatHistory, 'assistant', { id: 'a-stale', card: true, stale: true });
    assert.equal(window.MessageActions.rowRevertActionFor(live), 'revert');
    assert.ok(kebabKeys(live).indexOf('revert') !== -1);
    assert.ok(kebabKeys(live).indexOf('rewind_reply') !== -1);
    assert.equal(window.MessageActions.rowRevertActionFor(stale), 'og_revert');
    assert.equal(kebabKeys(stale).indexOf('revert'), -1);
});

test('14 mutation tier possible: rewind and delete confirmations carry the tiered warning', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a-bash', shell: 'bash' });
    assert.equal(window.TurnRevertScope.turnMutationTier(reply), 'possible');
    assert.equal(typeof window.MessageActions.mutationWarning, 'function',
        'mutationWarning helper is missing');
    const text = window.MessageActions.mutationWarning('possible');
    assert.match(text, new RegExp(POSSIBLE_TIER_WARNING));
    const none = window.MessageActions.mutationWarning('none');
    assert.equal(none, '', 'none-tier warning must be empty');
});

test('14 NEGATIVE: mutation-tier operand -- a read-only turn does not carry the possible warning', () => {
    loadRegistry();
    assert.equal(window.MessageActions.mutationWarning('none'), '');
});

test('14 Heartbeat-pinned reply: Rewind and Delete allowed; confirmation names the pin', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const pinned = turn(chatHistory, 'assistant', { id: 'a-pin', pinned: true });
    const keys = kebabKeys(pinned);
    assert.ok(keys.indexOf('rewind_reply') !== -1);
    assert.ok(keys.indexOf('delete_message') !== -1);
    assert.equal(typeof window.MessageActions.heartbeatPinWarning, 'function',
        'heartbeatPinWarning helper is missing');
    assert.equal(window.MessageActions.heartbeatPinWarning(pinned), HEARTBEAT_PIN_WARNING);
});

test('14 NEGATIVE: heartbeat pin operand -- an unpinned reply does not name the pin', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    assert.equal(window.MessageActions.heartbeatPinWarning(reply), '');
});

test('14 pending Ask-First approval: treated as streaming -- Stop only', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const pending = turn(chatHistory, 'assistant', { id: 'a-ask', pendingApproval: true });
    assert.deepEqual(window.MessageActions.kebabItemsFor(pending), ['stop']);
    assert.deepEqual(window.MessageActions.rowActionsFor(pending), ['stop']);
});

test('14 NEGATIVE: pending-approval operand -- a finished reply is not Stop-only', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    assert.notEqual(window.MessageActions.kebabItemsFor(reply)[0], 'stop');
    assert.ok(kebabKeys(reply).indexOf('rewind_reply') !== -1);
});

test('14 last reply offers Regenerate; mid-chat rewind names the later-message count', () => {
    loadRegistry();
    const last = window.MessageActions.trayActionsFor({
        role: 'assistant', isLastAi: true, isStreaming: false,
    });
    const mid = window.MessageActions.trayActionsFor({
        role: 'assistant', isLastAi: false, isStreaming: false,
    });
    assert.ok(last.indexOf('regenerate') !== -1);
    assert.equal(mid.indexOf('regenerate'), -1);
    const { chatHistory } = bootDom();
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    turn(chatHistory, 'user', { id: 'u2' });
    turn(chatHistory, 'assistant', { id: 'a2' });
    const text = window.MessageActions.rewindPreviewDeclaration('reply', 2);
    assert.match(text, /2 messages after it/);
    assert.equal(window.MessageActions.laterMessageCount(reply), 2);
});

test('14 user message: Revert chat and files, Fork, Fork and revert, Delete -- unchanged', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    const user = turn(chatHistory, 'user', { id: 'u1' });
    assert.deepEqual(window.MessageActions.kebabItemsFor(user),
        ['og_revert', 'fork', 'fork_and_revert', 'sep', 'delete_message']);
});

test('14 two windows: turn_in_flight blocks rewind; the gate and the actions share state', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    eval(read('js', 'features', 'chatsync', 'chat-sync.js'));
    eval(read('js', 'components', 'kebab-menu.js'));
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    assert.equal(typeof window.ChatSync.isTurnInFlight, 'function',
        'ChatSync.isTurnInFlight is missing; actions cannot share the composer lock');
    window.ChatSync.setTurnInFlight(true);
    assert.equal(window.ChatSync.isTurnInFlight(), true);
    const prompt = global.document.getElementById('prompt-input');
    assert.equal(prompt.getAttribute('aria-disabled'), 'true',
        'composer lock and the action gate drifted');
    const called = [];
    window.revertService = {
        previewRewind(idx) { called.push(idx); },
        previewFork() {},
        previewForkAndRewind() {},
    };
    window.KebabMenu.activate('og_revert', reply);
    assert.deepEqual(called, [], 'rewind fired while turn_in_flight held the composer');
    window.ChatSync.setTurnInFlight(false);
    window.KebabMenu.activate('og_revert', reply);
    assert.deepEqual(called, [1], 'rewind stayed blocked after the turn ended');
});

test('14 phone sheet: same set as the desktop menu; Play labelled Stop while speaking; Delete last and red', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    window.MessageActions.registerAction('play', {
        label: 'Play', action: 'play', icon: 'play', kind: 'write', roles: ['assistant'],
    });
    window.ReadAloud = { isSpeaking: (node) => node.getAttribute('data-msg-id') === 'a-speak' };
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    const speaking = turn(chatHistory, 'assistant', { id: 'a-speak' });
    const menuActions = kebabKeys(reply).map((key) => window.MessageActions.MENU_DEFS[key].action);
    const sheetActions = window.MessageActions.sheetItemsFor(reply).map((item) => item.action);
    menuActions.forEach((action) => {
        assert.ok(sheetActions.indexOf(action) !== -1, 'sheet dropped menu action ' + action);
    });
    const sheet = window.MessageActions.sheetItemsFor(speaking);
    const play = sheet.find((item) => item.action === 'play');
    assert.ok(play, 'sheet dropped Play');
    assert.equal(play.label, 'Stop', 'Play was not labelled Stop while speaking');
    const last = sheet[sheet.length - 1];
    assert.equal(last.action, 'delete_message');
    assert.equal(last.tone, 'destructive');
});

test('14 keyboard and screen reader: row is a toolbar; menuitems; arrows, Enter, Escape; destructive announced', () => {
    const { chatHistory, body } = bootDom();
    loadRegistry();
    eval(read('js', 'components', 'kebab-menu.js'));
    eval(read('js', 'components', 'message-actions.js'));
    turn(chatHistory, 'user', { id: 'u1' });
    const reply = turn(chatHistory, 'assistant', { id: 'a1' });
    window.MessageActions.mountTurn(reply);
    const row = reply.querySelector('.hr-msg-actions');
    assert.equal(row.getAttribute('role'), 'toolbar');
    const called = [];
    window.revertService = {
        previewRewind(idx) { called.push(['rewind', idx]); },
        previewFork(idx) { called.push(['fork', idx]); },
        previewForkAndRewind() {},
    };
    const anchor = makeEl('button', 'hr-msg-action');
    window.KebabMenu.open(anchor, reply);
    const menu = body.children.find((c) => c.classList && c.classList.contains('kebab-menu'));
    assert.ok(menu);
    const items = menu.querySelectorAll('.kebab-menuitem');
    items.forEach((btn) => {
        assert.equal(btn.getAttribute('role'), 'menuitem');
        if (btn.getAttribute('data-tone') === 'destructive') {
            const announced = (btn.getAttribute('aria-label') || '') + ' ' + (btn.textContent || '');
            assert.match(announced, /destructive/i,
                btn.getAttribute('data-action') + ' did not announce destructive');
        }
    });
    items[0].focus();
    (menu._listeners.keydown || []).forEach((fn) => fn({ key: 'ArrowDown', preventDefault() {} }));
    assert.equal(global.document.activeElement, items[1]);
    (menu._listeners.keydown || []).forEach((fn) => fn({ key: 'Enter', preventDefault() {} }));
    assert.ok(called.length > 0, 'Enter did not activate');
    window.KebabMenu.open(anchor, reply);
    const menu2 = body.children.find((c) => c.classList && c.classList.contains('kebab-menu'));
    (menu2._listeners.keydown || []).forEach((fn) => fn({ key: 'Escape', preventDefault() {} }));
    const stillOpen = body.children.find((c) => c.classList && c.classList.contains('kebab-menu'));
    assert.equal(stillOpen, undefined, 'Escape did not close the menu');
});

test('14 unknown role: Copy only, until the role-enumeration test classifies it', () => {
    const { chatHistory } = bootDom();
    loadRegistry();
    const mystery = turn(chatHistory, 'narrator', { id: 'n1' });
    assert.deepEqual(window.MessageActions.rowActionsFor(mystery), ['copy']);
    assertNoDestructive(kebabKeys(mystery), 'unknown role');
    assert.equal(window.MessageActions.CLASSIFIED_ROLES.narrator, undefined,
        'narrator must stay unclassified so the enumeration test still fails it');
});
