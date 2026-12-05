/**
 * plan-approval-card.js -- the plan card: the AI proposes a plan, the person
 * approves it or keeps planning (toolsfirst S5).
 *
 * Reached from the existing `approval_request` path: rebuild-approval-card.js
 * hands a card whose `decision_card_kind` is "plan" to renderPlanCard (through
 * window.PlanApprovalCard; the approval handler, handlers/approval.js, loads this
 * module, so the card module itself stays import-free for its tests). The card
 * answers on the same endpoint as every approval card:
 *   Approve        -> POST action:'accept' -- plan mode ends; the chat returns to
 *                     the mode the server named (context.return_mode)
 *   Keep planning  -> opens a words box; Send posts action:'steer' + the words,
 *                     which reach the AI verbatim; plan mode stays on
 *
 * The plan is drawn as markdown by the chat's own library (marked) with every
 * piece of raw HTML turned into its text, then kept to plain formatting elements
 * (_keepSafe) -- never raw HTML, and never the chat's action widgets (<shell>,
 * <file>, <patch> ...), so a plan can never grow a Run button. The chat's
 * formatAIResponseSafe is the fallback only: it folds every newline into <br>
 * before markdown runs, so a plan opening with a heading became one long heading.
 *
 * It keeps the approval card's class names (.rac-card, .rac-actions .rac-btn,
 * .rac-btn-yes, .rac-btn-other) so the phone's pinned buttons (approval-pinned.js)
 * mirror it with no special case. Its stylesheet loads itself (index.html is not
 * this component's to edit). Guide: docs/Master-Project-Guide/rebuild/backend/plan-exit.md.
 */

const _APPROVE_ENDPOINT = '/api/engine-rebuild/approve';
const _CSS_ID = 'plan-approval-card-css';

// The chat renderer turns these tags into action widgets; on a plan card they are
// text. A zero-width space after '<' keeps the widget patterns from matching while
// the page's sanitiser still escapes the '<' as usual.
const _WIDGET_TAG = /<(\/?\s*(?:thought|file|shell|delete|patch|search|replace|tool|artifact)\b)/gi;
const _ENCODED_TAG = /&lt;(\/?\s*(?:thought|patch|search|replace)\b)/gi;

// What may stay in the drawn plan (element local names). Anything else becomes its own text.
const _SAFE_TAGS = new Set(['p', 'br', 'strong', 'em', 'b', 'i', 'u', 's', 'del', 'code', 'pre',
    'ul', 'ol', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'hr', 'a', 'span', 'div',
    'table', 'thead', 'tbody', 'tr', 'th', 'td']);
const _SAFE_ATTRS = new Set(['class', 'href', 'title']);

let _seq = 0;

function _ensureCss() {
    if (typeof document === 'undefined' || document.getElementById(_CSS_ID)) return;
    const link = document.createElement('link');
    link.id = _CSS_ID;
    link.rel = 'stylesheet';
    link.href = new URL('./plan-approval-card.css', import.meta.url).href;
    document.head.appendChild(link);
}

function _modeLabel(mode) {
    const entry = window.ModeCatalogue && window.ModeCatalogue.getMode
        ? window.ModeCatalogue.getMode(mode) : null;
    return entry ? entry.display_name : (mode || 'the default');
}

function _keepSafe(root) {
    const walk = (node) => {
        Array.from(node.children).forEach((child) => {
            if (!_SAFE_TAGS.has(String(child.localName || '').toLowerCase())) {
                child.replaceWith(document.createTextNode(child.textContent || ''));
                return;
            }
            Array.from(child.attributes).forEach((attr) => {
                const name = attr.name.toLowerCase();
                const bad = !_SAFE_ATTRS.has(name)
                    || (name === 'href' && !/^(https?:|#|\/(?!\/))/i.test(attr.value.trim()));
                if (bad) child.removeAttribute(attr.name);
            });
            if (child.localName === 'a') {
                child.setAttribute('target', '_blank');
                child.setAttribute('rel', 'noopener noreferrer');
            }
            walk(child);
        });
    };
    walk(root);
    return root;
}

function _escape(text) {
    return String(text == null ? '' : text)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// The chat's own markdown library (marked, loaded by index.html), in a private
// instance so the chat's options are never touched. Raw HTML in the plan renders
// as its text. Built on first use; null until marked is on the page.
let _md = null;
function _markdown() {
    if (_md) return _md;
    const lib = window.marked;
    if (!lib || typeof lib.Marked !== 'function') return null;
    _md = new lib.Marked({
        gfm: true,
        breaks: true,
        renderer: { html: (token) => _escape(token && typeof token === 'object' ? token.text : token) },
    });
    return _md;
}

/** The plan as safe DOM. Exported for the tests. */
export function planBody(markdown) {
    const box = document.createElement('div');
    box.className = 'pac-plan';
    const source = String(markdown || '');
    const md = _markdown();
    const tpl = document.createElement('template');
    if (md) {
        tpl.innerHTML = md.parse(source);
    } else if (typeof window.formatAIResponseSafe === 'function') {
        // No markdown library: the chat's renderer, with its action tags disarmed.
        const text = source.replace(_ENCODED_TAG, '&​lt;$1').replace(_WIDGET_TAG, '<​$1');
        tpl.innerHTML = window.formatAIResponseSafe(text, 'plan-card-' + _seq);
    } else {
        box.textContent = source;    // no renderer on this page: the plan as plain text
        return box;
    }
    box.appendChild(_keepSafe(tpl.content));
    return box;
}

function _el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
}

// fix-1: a card closed by another device's answer or by the reply ending never takes
// the person's unsent words with it -- a non-empty box stays open, read-only, labelled
// as not sent, with one button that puts them in the message box.
function _keepWords(card) {
    const box = card.querySelector('.pac-words');
    const area = card.querySelector('.pac-words-input');
    if (!box || !area || !area.value.trim()) return false;
    area.readOnly = true;
    area.removeAttribute('aria-invalid');
    box.hidden = false;
    box.classList.add('pac-words-kept');
    const label = box.querySelector('.pac-words-label');
    if (label) label.textContent = 'Your words were not sent.';
    const hint = box.querySelector('.pac-words-hint');
    if (hint) hint.remove();
    const copy = _el('button', 'pac-copy', 'Copy to message box');
    copy.type = 'button';
    copy.addEventListener('click', () => {
        const input = document.getElementById('prompt-input');
        if (!input) return;
        const text = area.value;
        if (input.value.indexOf(text) === -1) {     // a second press adds nothing twice
            input.value = input.value.trim() ? input.value.replace(/\s+$/, '') + '\n\n' + text : text;
            input.dispatchEvent(new Event('input', { bubbles: true }));
        }
        input.focus();
    });
    box.appendChild(copy);
    return true;
}

function _settle(card, icon, words, tone, keepWords) {
    const actions = card.querySelector('.rac-actions');
    const box = card.querySelector('.pac-words');
    const error = card.querySelector('.pac-error');
    if (error) error.hidden = true;
    if (box && !(keepWords && _keepWords(card))) box.hidden = true;
    if (!actions) return;
    actions.textContent = '';
    const line = _el('span', 'rac-status pac-status' + (tone ? ' pac-status-' + tone : ''));
    line.setAttribute('role', 'status');
    const i = _el('i', 'fa-solid ' + icon);
    i.setAttribute('aria-hidden', 'true');
    line.appendChild(i);
    line.appendChild(document.createTextNode(' ' + words));
    actions.appendChild(line);
    card.setAttribute('data-pac-state', 'answered');
}

async function _answer(card, body, onDone) {
    const actions = card.querySelector('.rac-actions');
    const buttons = actions ? Array.from(actions.querySelectorAll('button')) : [];
    buttons.forEach((b) => { b.disabled = true; });
    card.setAttribute('aria-busy', 'true');
    let resolved = false;
    let reached = false;
    try {
        const res = await fetch(_APPROVE_ENDPOINT, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        reached = res.ok;
        if (res.ok) resolved = (await res.json()).resolved === true;
    } catch (err) {
        console.error('[PlanCard] answer failed:', err);
    }
    card.removeAttribute('aria-busy');
    if (resolved) { onDone(); return; }
    if (reached) {
        _settle(card, 'fa-clock-rotate-left', 'Already answered, or this reply has ended.', 'muted', true);
        return;
    }
    // Not sent: everything stays as it was (the words included) so the person can try again.
    buttons.forEach((b) => { b.disabled = false; });
    const hint = card.querySelector('.pac-error');
    if (hint) hint.hidden = false;
}

/**
 * Draw the plan card for an `approval_request` event whose card kind is "plan".
 * @param {object} eventData -- { session_id, tool_use_id, context: { plan, return_mode, held_mode } }
 * @param {HTMLElement} container
 */
export function renderPlanCard(eventData, container) {
    if (!container) return null;
    _ensureCss();
    const ctx = eventData.context || {};
    const sessionId = eventData.session_id || '';
    const plan = typeof ctx.plan === 'string' ? ctx.plan
        : ((eventData.input && eventData.input.plan) || '');
    const back = _modeLabel(ctx.return_mode || 'code');
    const held = ctx.held_mode ? _modeLabel(ctx.held_mode) : '';
    const id = 'pac-' + (++_seq);

    const card = _el('div', 'rac-card pac-card');
    card.id = id;
    card.setAttribute('role', 'group');
    card.setAttribute('aria-label', 'Plan ready for your review');
    card.setAttribute('data-session-id', sessionId);
    card.setAttribute('data-tool-use-id', eventData.tool_use_id || '');
    card.setAttribute('data-card-kind', 'plan');
    card.setAttribute('data-pin-title', 'Plan ready');

    const bar = _el('div', 'rac-title-bar pac-title-bar');
    const icon = _el('i', 'fa-solid fa-clipboard-list rac-title-icon pac-title-icon');
    icon.setAttribute('aria-hidden', 'true');
    bar.appendChild(icon);
    bar.appendChild(_el('span', 'rac-title-text', 'Plan ready for your review'));
    bar.appendChild(_el('span', 'rac-tool-name pac-return', 'Then ' + back));
    card.appendChild(bar);

    card.appendChild(_el('p', 'pac-lead',
        'The AI has finished planning and is waiting for you. Nothing has changed yet.'));
    const scroller = _el('div', 'pac-plan-scroll');
    scroller.setAttribute('tabindex', '0');
    scroller.setAttribute('aria-label', 'The plan');
    scroller.appendChild(planBody(plan));
    card.appendChild(scroller);

    const note = _el('p', 'pac-note', 'Approve ends plan mode and returns this chat to '
        + back + ' mode. Keep planning stays in plan mode.');
    if (held) {
        note.appendChild(document.createTextNode(' It was in ' + held + ' mode before; '
            + held + ' needs your typed consent each time, so it is not turned back on.'));
    }
    card.appendChild(note);

    const words = _el('div', 'pac-words');
    words.hidden = true;
    const label = _el('label', 'pac-words-label', 'What should change in the plan?');
    label.setAttribute('for', id + '-words');
    const area = _el('textarea', 'pac-words-input');
    area.id = id + '-words';
    area.rows = 3;
    area.placeholder = 'Your words go to the AI exactly as you write them.';
    words.appendChild(label);
    words.appendChild(area);
    words.appendChild(_el('span', 'pac-words-hint', 'Ctrl+Enter sends. Esc closes this box.'));
    card.appendChild(words);

    const error = _el('p', 'pac-error', 'Not sent -- check the connection and try again.');
    error.hidden = true;
    error.setAttribute('role', 'alert');
    card.appendChild(error);

    const actions = _el('div', 'rac-actions pac-actions');
    const yes = _el('button', 'rac-btn rac-btn-yes pac-btn', 'Approve, back to ' + back);
    yes.type = 'button';
    const keep = _el('button', 'rac-btn rac-btn-other pac-btn', 'Keep planning');
    keep.type = 'button';
    keep.setAttribute('aria-expanded', 'false');
    keep.setAttribute('aria-controls', id + '-words');
    actions.appendChild(yes);
    actions.appendChild(keep);
    card.appendChild(actions);

    const send = () => {
        if (card.hasAttribute('data-pac-state')) return;   // closed: the kept words are read-only
        const text = area.value;
        if (!text.trim()) {
            area.focus();
            area.setAttribute('aria-invalid', 'true');
            return;
        }
        area.removeAttribute('aria-invalid');
        error.hidden = true;
        _answer(card, { session_id: sessionId, action: 'steer', steer_text: text },
            () => _settle(card, 'fa-pen-to-square', 'Sent to the AI. Still planning.', ''));
    };
    yes.addEventListener('click', () => {
        error.hidden = true;
        _answer(card, { session_id: sessionId, action: 'accept' },
            () => _settle(card, 'fa-circle-check', 'Approved. Back to ' + back + ' mode.', 'ok'));
    });
    keep.addEventListener('click', () => {
        if (words.hidden) {
            words.hidden = false;
            keep.textContent = 'Send';
            keep.setAttribute('aria-expanded', 'true');
            area.focus();
            return;
        }
        send();
    });
    area.addEventListener('keydown', (event) => {
        if (card.hasAttribute('data-pac-state')) return;
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
            event.preventDefault();
            send();
        } else if (event.key === 'Escape') {
            // Close the box; what was typed stays for the next Keep planning.
            event.preventDefault();
            words.hidden = true;
            keep.textContent = 'Keep planning';
            keep.setAttribute('aria-expanded', 'false');
            keep.focus();
        }
    });

    container.appendChild(card);
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
    return card;
}

// A reply that ends while its plan card waits closes the card: the server kept plan mode.
function _closeWaiting(chatId) {
    const here = window.currentChat || 'default.json';
    if (chatId && chatId !== here) return;
    document.querySelectorAll('.pac-card:not([data-pac-state])').forEach((card) => {
        _settle(card, 'fa-circle-pause', 'This reply ended before you answered. Plan mode is still on.', 'muted', true);
    });
}

if (typeof window !== 'undefined') {
    if (window.ChatSync && typeof window.ChatSync.listen === 'function') {
        window.ChatSync.listen((event) => {
            if (event && event.type === 'turn_ended') _closeWaiting(event.chat_id);
        });
    }
    window.PlanApprovalCard = { renderPlanCard, planBody, closeWaiting: _closeWaiting };
}
