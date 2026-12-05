/*
 * One saved key in Settings > Model & providers > API keys (settingslift S4,
 * spec C7 key rows, mockup-v2 "Model & providers" AFTER frames).
 *
 *   [A]  Work                                  (Working) [Check key] [...]
 *        Anthropic . sk-ant-...4f2a . added Sep 1, 2026
 *        Used by Claude Opus, Claude Sonnet and 2 more
 *        (why it is not working, when it is not)
 *        (the answer of the last Check key, in words)
 *
 * The same geometry as a model row (roster.css): the mark, a two-line name
 * block, one C5 pill in the chip slot, then the actions. On a phone the pill
 * and Check key drop under the name block, as the model row's pill does.
 *
 * "Check key" asks the provider for its model list with this key (the plan's
 * words: it also refreshes the model list, and the button says so to a screen
 * reader and on hover). The answer is kept on the server, so the row says
 * Working / Not working after a reload. The key itself is never on the page.
 */
'use strict';

import { pill, announce } from './settings-status.js';
import { labelFor, post, isGone } from './api-keys-shared.js';

var CHECK_URL = '/api/agents/keys/check';
var NAMES_SHOWN = 3;
var NOT_REFRESHED = / ?The model list was not refreshed\.$/;
var serial = 0;

var MARKS = { anthropic: 'A', openai: 'O', google: 'G', vertex: 'V', xai: 'X', deepseek: 'D',
    azure_openai: 'AZ' };

/* The last check -> the row's pill. A key the provider turned down is "Not
 * working"; a check that could not reach the provider says only that, since
 * the key may be fine. An Azure key no model gives an address yet waits on
 * the person (kind needs_address): a neutral "Needs a model", never red. */
function statusOf(check) {
    if (!check) return { tone: 'off', text: 'Not checked', state: 'none' };
    if (check.ok) return { tone: 'ok', text: 'Working', state: 'ok' };
    if (check.kind === 'needs_address') return { tone: 'off', text: 'Needs a model', state: 'waiting' };
    if (check.kind === 'invalid' || check.kind === 'credits') {
        return { tone: 'err', text: 'Not working', state: 'bad' };
    }
    return { tone: 'off', text: 'Could not check', state: 'unknown' };
}

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function empty(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
}

function dateText(iso) {
    if (!iso) return '';
    var d = new Date(String(iso).length === 10 ? iso + 'T12:00:00' : iso);
    if (isNaN(d.getTime())) return '';
    try {
        return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
    } catch (err) {
        return String(iso).slice(0, 10);
    }
}

function paintStatus(slot, check) {
    empty(slot);
    var s = statusOf(check);
    slot.setAttribute('data-state', s.state);
    slot.appendChild(pill(s.tone, s.text));
}

function paintHelp(help, check) {
    var s = statusOf(check);
    var text = check && s.state !== 'ok' ? String(check.reason || '').replace(NOT_REFRESHED, '') : '';
    help.textContent = text;
    help.setAttribute('data-state', s.state);   // 'waiting' is the neutral colour, not the error red
    help.hidden = !text;
}

/* "Used by A, B and C" / "Used by A, B, C and 2 more": one quiet line, the
 * whole list on hover (title), like a model row's sub line. */
function usedByText(names) {
    names = names || [];
    if (!names.length) return 'Not used by a model yet.';
    if (names.length === 1) return 'Used by ' + names[0];
    if (names.length <= NAMES_SHOWN) {
        return 'Used by ' + names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
    }
    return 'Used by ' + names.slice(0, NAMES_SHOWN).join(', ') + ' and ' + (names.length - NAMES_SHOWN) + ' more';
}

function paintUsedBy(key) {
    var names = key.agent_names || [];
    var line = el('div', 'hr-keys-used' + (names.length ? '' : ' is-none'), usedByText(names));
    line.setAttribute('data-key-used-by', '1');
    if (names.length) line.setAttribute('title', 'Used by ' + names.join(', '));
    return line;
}

/* A check belongs to the key, not to one painted row: the list repaints in
 * place (after a change here; when the page is shown again or the window
 * regains focus; or when another tab says it changed a key -- see
 * api-keys-surface.js), and a check still running -- or the answer it gave --
 * shows on whichever row for that key is on screen, unless the server holds a
 * NEWER answer (another window checked the key since): then the server's wins.
 * key id -> { running: Promise | null, answer: {...} | null, serverAt: string } */
var checks = Object.create(null);

function forgetCheck(keyId) {
    delete checks[keyId];   // a replaced or removed key: its old answer no longer applies
}

/* A freshly opened list starts from what the server says; only a check still
 * running carries over (its answer lands when it comes). */
function forgetAnswers() {
    Object.keys(checks).forEach(function (id) {
        if (!checks[id].running) delete checks[id];
        else checks[id].answer = null;
    });
}

/* A disabled button drops keyboard focus to the page; a button that had it
 * gets it back when the check is done, unless the person moved on meanwhile
 * (keypool-b2b fix round: the person stays on the row they used). */
function setBusy(parts, busy) {
    var btn = parts.check;
    var doc = typeof document !== 'undefined' ? document : null;
    if (busy) btn.__hadFocus = !!doc && doc.activeElement === btn;
    btn.disabled = busy;
    if (busy) btn.setAttribute('aria-busy', 'true');
    else btn.removeAttribute('aria-busy');
    btn.querySelector('.hr-keys-check-text').textContent = busy ? 'Checking...' : 'Check key';
    if (!busy && btn.__hadFocus) {
        btn.__hadFocus = false;
        var now = doc && doc.activeElement;
        if ((!now || now === doc.body) && btn.isConnected !== false && typeof btn.focus === 'function') btn.focus();
    }
}

function showAnswer(parts, res) {
    var waiting = !res.ok && res.check && statusOf(res.check).state === 'waiting';
    parts.result.setAttribute('data-ok', res.ok ? '1' : (waiting ? 'wait' : '0'));
    parts.result.textContent = res.words;
    if (res.check) {
        paintStatus(parts.status, res.check);
        paintHelp(parts.help, res.check);
    }
    // the fresh answer says it all; the kept reason (shown after a reload) would repeat it
    if (res.words) parts.help.hidden = true;
}

function onScreen(row) {
    return row.isConnected !== false;
}

function timeOf(iso) {
    var t = Date.parse(iso || '');
    return isNaN(t) ? null : t;
}

/* Is the server's answer newer than the one remembered here? The server
 * numbers every check of a key (seq) and times it to the millisecond (at), so
 * two checks in one second still order; a HIGHER seq wins. An equal or lower
 * seq is not proof of an older check -- a key removed and added again restarts
 * its count at 1 -- so then, and when either lacks a seq, the times decide
 * (the same check has the same time, so it never counts as newer). An
 * answer that carries neither (the check did not finish) gives way as soon as
 * the server has a different answer from the one it had when that check
 * started. */
function serverIsNewer(serverCheck, c) {
    var serverAt = serverCheck && serverCheck.at;
    if (!serverAt) return false;
    var mineCheck = c.answer && c.answer.check;
    if (!mineCheck || (!mineCheck.at && typeof mineCheck.seq !== 'number')) return serverAt !== c.serverAt;
    if (typeof serverCheck.seq === 'number' && typeof mineCheck.seq === 'number') {
        if (serverCheck.seq > mineCheck.seq) return true;   // equal or lower: the times decide
    }
    var ownAt = timeOf(mineCheck.at);
    var otherAt = timeOf(serverAt);
    return ownAt !== null && otherAt !== null && otherAt > ownAt;
}

function followCheck(parts, key, actions) {
    var c = checks[key.id];
    if (!c) return;
    if (c.answer && serverIsNewer(key.last_check, c)) c.answer = null;
    if (c.answer) showAnswer(parts, c.answer);
    if (!c.running) return;
    setBusy(parts, true);
    c.running.then(function (res) {
        if (res.gone) return;
        tellAnswer(parts, key, actions, res);
    });
}

/* The answer reaches the row on screen (the one that asked, or the row a
 * repaint drew while it ran -- never both). A key that does not work:
 * actions.failed may open its setup guide at the step that fixes it, and then
 * says these words with its own, as one message. */
function tellAnswer(parts, key, actions, res) {
    showAnswer(parts, res);
    if (onScreen(parts.row)) {
        var said = !res.ok && actions && typeof actions.failed === 'function'
            && actions.failed(key, res.check, res.words) === true;
        if (!said) announce(parts.row, res.words);
    }
    setBusy(parts, false);
}

function runCheck(parts, key, actions) {
    var c = checks[key.id] || (checks[key.id] = { running: null, answer: null, serverAt: '' });
    if (parts.check.disabled || c.running) return;
    c.answer = null;
    c.serverAt = (key.last_check && key.last_check.at) || '';
    setBusy(parts, true);
    parts.result.removeAttribute('data-ok');
    parts.result.textContent = '';
    c.running = post(CHECK_URL, { id: key.id }).then(function (answer) {
        if (isGone(answer)) {
            // removed or replaced in another window: the list reloads and says so
            delete checks[key.id];
            if (typeof actions.gone === 'function') actions.gone();
            return { gone: true };
        }
        var body = answer.body || {};
        var ok = answer.status === 200 && body.ok === true;
        var words = body.reason || (answer.status === 200 ? '' : (body.error || 'The check did not finish.'));
        var check = answer.status === 200 ? { ok: ok, kind: body.kind, reason: body.reason, at: body.at,
            seq: body.seq } : null;
        if (check) key.last_check = check;
        var res = { ok: ok, words: words, check: check };
        if (checks[key.id] === c) {
            c.answer = res;
            c.running = null;
        }
        if (typeof actions.checked === 'function') actions.checked(key, check);
        return res;
    });
    c.running.then(function (res) {
        if (!res.gone) tellAnswer(parts, key, actions, res);
    });
}

function paintCheck(key, row) {
    var btn = el('button', 'hr-set-btn hr-set-btn-ghost hr-keys-check');
    btn.setAttribute('type', 'button');
    btn.setAttribute('data-key-check', '1');
    var glyph = el('i', 'ri-shield-check-line');
    glyph.setAttribute('aria-hidden', 'true');
    btn.appendChild(glyph);
    btn.appendChild(el('span', 'hr-keys-check-text', 'Check key'));
    var why = 'Checks the key with ' + labelFor(key) + ' and refreshes the model list.';
    var desc = el('span', 'hr-roster-sr', why);
    desc.id = 'hr-keys-check-desc-' + (++serial);
    btn.setAttribute('aria-describedby', desc.id);
    btn.setAttribute('title', why);
    row.appendChild(desc);
    return btn;
}

/* The menus open right now, so a repaint can close them before their rows
 * leave the page (their key listeners sit on the document). */
var openMenus = [];

function closeMenusIn(container) {
    openMenus.slice().forEach(function (m) {
        if (!container || typeof container.contains !== 'function' || container.contains(m.wrap)) m.close(false);
    });
}

/* The "..." menu: Rename, Replace key, Remove -- the menu-button pattern its
 * roles declare: opening focuses the first item; Up / Down move (and wrap),
 * Home / End jump; Esc closes and returns focus to "..."; Tab closes and
 * moves on from "..."; a click outside closes it. Choosing an item puts focus
 * back on "..." BEFORE its dialog opens, so the dialog returns focus there on
 * Cancel or Esc (the dialog remembers what had focus when it opened). */
function paintMenu(key, actions) {
    var wrap = el('div', 'hr-roster-menu-wrap hr-keys-menu-wrap');
    var button = el('button', 'hr-roster-menu-btn', '⋯');
    button.setAttribute('type', 'button');
    button.setAttribute('data-key-menu', '1');
    button.setAttribute('aria-haspopup', 'menu');
    button.setAttribute('aria-expanded', 'false');
    button.setAttribute('aria-label', 'More actions for the ' + key.name + ' key');
    var list = el('div', 'hr-roster-menu');
    list.setAttribute('role', 'menu');
    list.setAttribute('data-key-menu-list', '1');
    list.hidden = true;
    var items = [['Rename', 'data-key-rename', actions.rename], ['Replace key', 'data-key-replace', actions.replace],
        ['Remove', 'data-key-remove', actions.remove]];
    var buttons = [];
    var self = { wrap: wrap, close: close };
    function close(refocus) {
        list.hidden = true;
        button.setAttribute('aria-expanded', 'false');
        document.removeEventListener('click', outside, true);
        document.removeEventListener('keydown', onKey, true);
        openMenus = openMenus.filter(function (m) { return m !== self; });
        if (refocus) button.focus();
    }
    function outside(ev) {
        if (wrap.isConnected === false || !wrap.contains(ev.target)) close(false);
    }
    function move(ev, to) {
        ev.preventDefault();
        ev.stopPropagation();
        buttons[(to + buttons.length) % buttons.length].focus();
    }
    function onKey(ev) {
        if (wrap.isConnected === false) { close(false); return; }   // its row was repainted away: hands off
        var at = buttons.indexOf(document.activeElement);
        if (ev.key === 'Escape' || ev.key === 'Esc') {
            ev.stopPropagation();   // Esc closes the menu, not Settings
            close(true);
        } else if (ev.key === 'Tab') {
            close(true);            // no preventDefault: Tab then moves on from "..."
        } else if (ev.key === 'ArrowDown') {
            move(ev, at + 1);
        } else if (ev.key === 'ArrowUp') {
            move(ev, at < 0 ? buttons.length - 1 : at - 1);
        } else if (ev.key === 'Home') {
            move(ev, 0);
        } else if (ev.key === 'End') {
            move(ev, buttons.length - 1);
        }
    }
    items.forEach(function (it) {
        var b = el('button', 'hr-roster-menu-item' + (it[1] === 'data-key-remove' ? ' is-danger' : ''), it[0]);
        b.setAttribute('type', 'button');
        b.setAttribute('role', 'menuitem');
        b.setAttribute('tabindex', '-1');   // one Tab stop: the arrows move inside
        b.setAttribute(it[1], '1');
        b.addEventListener('click', function () { close(true); it[2](); });
        buttons.push(b);
        list.appendChild(b);
    });
    button.addEventListener('click', function () {
        if (!list.hidden) { close(false); return; }
        list.hidden = false;
        button.setAttribute('aria-expanded', 'true');
        openMenus.push(self);
        document.addEventListener('click', outside, true);
        document.addEventListener('keydown', onKey, true);
        buttons[0].focus();
    });
    wrap.appendChild(button);
    wrap.appendChild(list);
    return wrap;
}

function paintKeyRow(key, actions) {
    var row = el('article', 'hr-keys-row');
    row.setAttribute('data-key-row', key.id);
    row.setAttribute('data-provider', key.provider || '');
    row.setAttribute('role', 'listitem');
    row.setAttribute('tabindex', '-1');
    var mark = el('span', 'hr-roster-mark hr-keys-mark', MARKS[key.provider] || '?');
    mark.setAttribute('aria-hidden', 'true');
    row.appendChild(mark);

    var main = el('div', 'hr-keys-main');
    var name = el('span', 'hr-keys-name', key.name);
    name.setAttribute('data-key-name', '1');
    main.appendChild(name);

    var meta = [labelFor(key), key.preview];
    if (dateText(key.created_at)) meta.push('added ' + dateText(key.created_at));
    var metaLine = el('div', 'hr-keys-meta');
    metaLine.setAttribute('data-key-meta', '1');
    meta.filter(Boolean).forEach(function (part, i) {
        if (i) metaLine.appendChild(el('span', 'hr-keys-meta-sep', ' · '));
        metaLine.appendChild(el('span', 'hr-keys-meta-part', part));   // wraps whole on a phone
    });
    main.appendChild(metaLine);
    main.appendChild(paintUsedBy(key));
    var help = el('p', 'hr-keys-help');
    help.setAttribute('data-key-help', '1');
    paintHelp(help, key.last_check);
    main.appendChild(help);
    var result = el('p', 'hr-keys-result');
    result.setAttribute('data-key-result', '1');   // read out once, by announce()
    main.appendChild(result);
    row.appendChild(main);

    var status = el('span', 'hr-keys-status');
    status.setAttribute('data-key-status', '1');
    paintStatus(status, key.last_check);
    row.appendChild(status);
    var check = paintCheck(key, row);
    row.appendChild(check);
    row.appendChild(paintMenu(key, actions));

    var parts = { row: row, check: check, status: status, help: help, result: result };
    check.addEventListener('click', function () { runCheck(parts, key, actions); });
    followCheck(parts, key, actions);
    return row;
}

export { paintKeyRow, statusOf, dateText, usedByText, forgetCheck, forgetAnswers, closeMenusIn,
    serverIsNewer };
