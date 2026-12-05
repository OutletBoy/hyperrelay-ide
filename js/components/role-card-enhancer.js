/**
 * role-card-enhancer.js -- Transform a generic tool_result card into a
 * styled role-event card when it is a role_write result carrying a role_event, or a
 * make-up card when it is a makeup_write result carrying a makeup_event (aimakeup C4).
 * The card's data-tool-name decides: the same JSON from any other tool is left alone.
 *
 * Shared by:
 *   - js/features/streaming/handlers/tool-execution/result.js (live stream)
 *   - js/features/history-poller.js (post-load chat replay)
 *
 * Idempotent: marks the card with data-role-card-mounted and skips on re-entry.
 */

const _ACTION_COLORS = {
    create: '#4ade80',
    update: '#d4d4d8',
    delete: '#fda4af',
};
const _ACTION_ICONS = {
    create: 'fa-plus-circle',
    update: 'fa-pen',
    delete: 'fa-trash',
};
const _ACTION_VERBS = {
    create: 'Role created successfully',
    update: 'Role updated successfully',
    delete: 'Role deleted successfully',
};

function _esc(value) {
    return String(value || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// aimakeup C4: makeup_write's result -- what changed, in plain words. The turn's
// existing Undo takes it back (the card carries the session id like the role card).
const _MAKEUP_VERBS = {
    edit_soul: 'Updated its soul',
    edit_dreams: 'Updated its dreams',
    add_personality: 'Added the personality',
    update_personality: 'Updated the personality',
};
const _MAKEUP_ICONS = {
    soul: 'fa-heart', dreams: 'fa-star', personality: 'fa-masks-theater', persona: 'fa-user-plus',
};
// persona c2a: the AI's switch of THIS chat's persona or role (makeup_write use_persona,
// role_write use_role) shows as a switch, whichever tool sent it.
const _SWITCH_ICON = 'fa-arrow-right-arrow-left';
const _SWITCHES = ['use_persona', 'use_role'];
const _UNDO_NOTE = 'Undo: revert the turn to take it back.';
const _OLD_NOTE = 'Revert the turn to take it back.';

// persona c1 fix1 (R1): what happened, keyed on evt.change (the server's real action),
// with the part's title. A chat saved before it has no change field and keeps the
// words above; a change this page does not know reads one plain sentence.
function _q(name) { return "'" + String(name) + "'"; }
function _part(evt) {
    const kind = evt.kind === 'soul' ? 'soul' : 'dreams';
    if (!evt.name) return 'the opening of its ' + kind;
    return kind === 'dreams' ? 'the dream ' + _q(evt.name) : 'the part ' + _q(evt.name) + ' of its soul';
}
function _named(noun, evt) { return evt.name ? noun + ' ' + _q(evt.name) : noun; }
const _CHANGE_WORDS = {
    add_section: (e) => (e.kind === 'soul'
        ? 'Added the part ' + _q(e.name) + ' to its soul.' : 'Added the dream ' + _q(e.name) + '.'),
    edit_section: (e) => (e.new_name
        ? 'Renamed ' + _part(e) + ' to ' + _q(e.new_name) + '.' : 'Changed ' + _part(e) + '.'),
    delete_section: (e) => 'Removed ' + _part(e) + '.',
    replace: (e) => (e.empty ? 'Emptied' : 'Rewrote') + ' its ' + (e.kind === 'soul' ? 'soul' : 'dreams') + '.',
    add_personality: (e) => 'Added ' + _named('the personality', e) + '.',
    edit_personality: (e) => 'Changed ' + _named('the personality', e) + '.',
    delete_personality: (e) => 'Moved ' + _named('the personality', e) + ' to the trash.',
    create_persona: (e) => 'Made ' + _named('the persona', e) + '.',
    use_persona: (e) => 'Switched this chat to ' + (e.name || 'another persona') + '.',
    use_role: (e) => ((e.role_id || e.id) === 'default'
        ? 'Switched this chat to no role.'
        : 'Switched this chat to the role ' + (e.name || e.role_id || e.id || 'another role') + '.'),
};
const _DOC_CHANGES = ['add_section', 'edit_section', 'delete_section', 'replace'];

function _makeupWords(evt) {
    if (typeof evt.change !== 'string') {           // an event from before fix1
        const verb = _MAKEUP_VERBS[evt.action];
        if (!verb) return { label: 'Changed its make-up', note: _OLD_NOTE };
        return { label: evt.kind === 'personality' && evt.name ? verb + ' ' + evt.name : verb, note: _OLD_NOTE };
    }
    const words = Object.prototype.hasOwnProperty.call(_CHANGE_WORDS, evt.change)
        && (_DOC_CHANGES.indexOf(evt.change) < 0 || evt.kind === 'soul' || evt.kind === 'dreams')
        ? _CHANGE_WORDS[evt.change] : null;
    if (!words) return { label: 'Changed its make-up.', note: _UNDO_NOTE };
    return {
        label: words(evt),
        note: evt.change === 'create_persona' ? 'Pick it in the Persona panel to use it.' : _UNDO_NOTE,
    };
}

function _mountMakeupCard(card, rewriteEl, evt) {
    const said = _makeupWords(evt || {});
    const label = said.label;
    const icon = _SWITCHES.indexOf(evt.change) >= 0 ? _SWITCH_ICON
        : (_MAKEUP_ICONS[evt.kind] || 'fa-user-pen');

    card.dataset.makeupCardMounted = '1';
    rewriteEl.innerHTML = '';
    const el = document.createElement('div');
    el.className = 'role-event-card makeup-event-card';
    el.setAttribute('data-makeup-kind', String(evt.kind || ''));
    el.style.cssText = [
        'display:flex', 'align-items:center', 'gap:12px', 'padding:12px 14px',
        'background:var(--zinc-900)', 'border:1px solid var(--zinc-700)',
        'border-radius:8px', 'margin-top:4px',
    ].join(';');
    el.innerHTML =
        '<i class="fa-solid ' + icon + '" aria-hidden="true" style="font-size:20px;color:var(--amber-400);flex-shrink:0"></i>' +
        '<div style="flex:1;min-width:0">' +
            '<div class="makeup-event-title" style="font-size:13px;font-weight:600;color:var(--zinc-200);overflow-wrap:anywhere">' +
                _esc(label) + '</div>' +
            '<div class="makeup-event-note" style="font-size:11px;color:var(--zinc-400);margin-top:2px;line-height:1.4">' +
                _esc(said.note) + '</div>' +
        '</div>';
    rewriteEl.appendChild(el);
    return true;
}

/**
 * Inspect a tool_result card and replace its body with a styled role card
 * when the payload carries a role_event.  Safe to call on any TRC card --
 * no-op when the content is not a role_write payload.
 *
 * @param {HTMLElement} card  - The .trc-card element to enhance.
 * @returns {boolean}         - true when the enhancement was applied.
 */
export function enhanceRoleCard(card) {
    if (!card || card.dataset.roleCardMounted === '1' || card.dataset.makeupCardMounted === '1') {
        return false;
    }

    // .trc-full holds the COMPLETE content when the result is long enough to
    // trigger the collapsible branch (shouldCollapse() in tool-result-card.js;
    // >5 lines or >320 chars). Reading from .trc-output in that case yields
    // preview + summary + full concatenated, which fails JSON.parse.
    // Short results live directly in .trc-output / .trc-body / pre.
    const fullEl = card.querySelector('.trc-full');
    const bodyEl = card.querySelector('.trc-output, .trc-body, pre');
    if (!fullEl && !bodyEl) return false;

    const text = (fullEl ? fullEl.textContent : bodyEl.textContent) || '';
    if (!text.trim().startsWith('{')) return false;

    let parsed;
    try {
        parsed = JSON.parse(text);
    } catch (_) {
        return false;
    }
    // Only the tool that wrote the change gets its card: a bash or web card whose text is
    // the same JSON (a curl of a page) stays what it is (aimakeup fix round 1, K5).
    // data-tool-name is stamped on every card by tool-result-card.js.
    const toolName = card.dataset ? card.dataset.toolName : '';
    const isMakeup = toolName === 'makeup_write' && !!(parsed && parsed.makeup_event);
    const isRole = toolName === 'role_write' && !!(parsed && parsed.role_event);
    if (!isMakeup && !isRole) return false;

    // Propagate session_id from the tool payload onto the card as the same
    // data-fdc-session-id attribute file-diff cards use. revert_service's
    // Stage 2 resolver walks [data-fdc-session-id] to recover the active
    // session_id; without this, role-only chats fall back to the sentinel
    // 'chat:<file>' and the revert preview shows "No files affected".
    if (typeof parsed.session_id === 'string' && parsed.session_id) {
        card.setAttribute('data-fdc-session-id', parsed.session_id);
    }

    // For the rewrite target, prefer the .trc-output container so we replace
    // the whole body (preview + details), not just .trc-full inside details.
    const rewriteEl = bodyEl || fullEl;
    if (!rewriteEl) return false;

    if (isMakeup) return _mountMakeupCard(card, rewriteEl, parsed.makeup_event);

    const evt = parsed.role_event;
    if (evt && evt.change === 'use_role') {
        return _mountMakeupCard(card, rewriteEl, Object.assign({ kind: 'role' }, evt));
    }
    const action = evt.action || 'create';
    const color = _ACTION_COLORS[action] || '#d4d4d8';
    const icon = _ACTION_ICONS[action] || 'fa-user-gear';
    const verb = _ACTION_VERBS[action] || 'Role changed';
    const displayName = evt.name || evt.role_id || 'unnamed';

    card.dataset.roleCardMounted = '1';
    rewriteEl.innerHTML = '';

    const roleCard = document.createElement('div');
    roleCard.className = 'role-event-card';
    roleCard.style.cssText = [
        'display:flex',
        'align-items:center',
        'gap:12px',
        'padding:12px 14px',
        'background:rgba(20,20,23,0.6)',
        'border:1px solid rgba(82,82,91,0.5)',
        'border-radius:8px',
        'margin-top:4px',
    ].join(';');

    const descHtml = evt.description
        ? '<div style="font-size:11px;color:#a1a1aa;margin-top:2px;line-height:1.4">'
            + _esc(evt.description) + '</div>'
        : '';

    roleCard.innerHTML =
        '<i class="fa-solid ' + icon + '" style="font-size:20px;color:' + color + ';flex-shrink:0"></i>' +
        '<div style="flex:1;min-width:0">' +
            '<div style="font-size:13px;font-weight:600;color:' + color + '">' +
                _esc(verb) + ': <span style="color:#e4e4e7">' + _esc(displayName) + '</span>' +
            '</div>' +
            descHtml +
        '</div>';

    rewriteEl.appendChild(roleCard);
    return true;
}

if (typeof window !== 'undefined') {
    window.RoleCardEnhancer = { enhanceRoleCard };
}
