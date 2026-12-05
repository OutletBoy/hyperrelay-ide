// js/components/provenance-pill.js
//
// ProvenancePill -- the "Forked from <Parent Chat Name>" pill that
// renders at the top of a fork chat's history view. Two visual variants:
//
//   (a) CLICKABLE  -- the parent chat still resolves in the dropdown's
//       chat list; clicking the pill switches the Chat Selector Dropdown
//       to the parent chat. cursor-pointer + hover state.
//
//   (b) DEGRADED   -- the parent chat has been deleted (does not appear
//       in the dropdown's chat list). The pill renders as static,
//       unclickable text with the same provenance information. No click
//       handler, no cursor-pointer, no hover-state highlight. Silent
//       degradation -- no error toast, no warning.
//
// Persistence is satisfied by the fork file's fork_provenance sentinel
// (the first message in the fork's JSON array). On every chat load this
// module reads the chat history, locates the sentinel (if any), and
// mounts the corresponding pill into a dedicated host above the chat
// container so the pill is visually separate from the chat-message
// stream. Slice 10 (Fork+Rewind) re-uses this component unchanged.
//
// Public API:
//
//   ProvenancePill.mount(host, {
//       parentChatId,        // string filename ("My Chat.json")
//       parentChatName,      // string or null; null -> degraded variant
//       onNavigate,          // function(parentChatId): void -- click target
//   }) -> { detach }
//
//   ProvenancePill.refresh(chatFile, {
//       availableChats,      // array of filenames from the dropdown's chat list
//       onNavigate,          // function(parentChatId): void
//   }) -> Promise<void>
//
//       Top-level helper invoked after every chat switch. Reads the
//       chat file from the server, finds the fork_provenance sentinel,
//       resolves the parent chat's display name, and mounts the pill
//       in the appropriate variant. If the chat is not a fork (no
//       sentinel found), any prior pill is torn down and no new pill
//       is mounted.

import { unwrapChatEnvelope } from '../services/chat-envelope-client.js';

'use strict';

const PILL_HOST_ID    = 'provenance-pill-host';
const PILL_TESTID     = 'provenance-pill';
const PILL_GLYPH_HTML =
    '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" focusable="false" class="provenance-pill-glyph">' +
    '<path d="M2.5 8a5.5 5.5 0 0 1 9.9-3.3l1-1.4a.5.5 0 0 1 .9.3v3.6a.5.5 0 0 1-.5.5h-3.6a.5.5 0 0 1-.4-.8l1.1-1.4a4 4 0 1 0 .7 4.6.75.75 0 0 1 1.3.7A5.5 5.5 0 0 1 2.5 8Z"/>' +
    '</svg>';

const FORK_PROVENANCE_ROLE = 'fork_provenance';

// Cache of the most recent mount so refresh() can tear down the prior
// pill before mounting a new one (or before leaving the host empty when
// the new chat is not a fork).
let _activeHandle = null;

// Locate (or lazily create) the dedicated host element above the chat
// container. Creating the host here keeps the pill DOM out of the
// chat-history stream so the history-poller's innerHTML swap cannot
// clobber it on the next poll tick.
function _getOrCreateHost() {
    if (typeof document === 'undefined') return null;
    let host = document.getElementById(PILL_HOST_ID);
    if (host) return host;
    const chatHistory = document.getElementById('chat-history');
    if (!chatHistory || !chatHistory.parentElement) return null;
    host = document.createElement('div');
    host.id = PILL_HOST_ID;
    host.className = 'provenance-pill-host';
    chatHistory.parentElement.insertBefore(host, chatHistory);
    return host;
}

function _stripChatExtension(filename) {
    if (typeof filename !== 'string') return '';
    return filename.replace(/\.json$/i, '');
}

// Pure mount: render a pill into the supplied host and wire its click
// path (clickable variant) or leave it inert (degraded variant). The
// returned handle exposes a detach() that removes the pill from the
// host without touching anything else in the host.
function mount(host, opts) {
    if (!host || typeof host.appendChild !== 'function') {
        return { detach: function () {} };
    }
    const parentChatId  = (opts && typeof opts.parentChatId === 'string') ? opts.parentChatId : '';
    const parentName    = (opts && typeof opts.parentChatName === 'string' && opts.parentChatName.length)
        ? opts.parentChatName
        : null;
    const onNavigate    = (opts && typeof opts.onNavigate === 'function') ? opts.onNavigate : null;
    const isDegraded    = parentName === null;

    const pill = document.createElement(isDegraded ? 'div' : 'button');
    pill.setAttribute('data-testid', PILL_TESTID);
    pill.setAttribute('data-parent-chat-id', parentChatId);
    pill.className = 'provenance-pill' + (isDegraded ? ' provenance-pill-degraded' : ' provenance-pill-clickable');

    // Accessibility: aria-live so screen readers announce the pill on
    // first render; role=status keeps the announcement at a polite
    // priority (spec §5.4). Degraded variant carries the same role so
    // assistive tech still surfaces the provenance text.
    pill.setAttribute('role', 'status');
    pill.setAttribute('aria-live', 'polite');

    const glyphSpan = document.createElement('span');
    glyphSpan.className = 'provenance-pill-icon';
    glyphSpan.innerHTML = PILL_GLYPH_HTML;
    pill.appendChild(glyphSpan);

    const labelSpan = document.createElement('span');
    labelSpan.className = 'provenance-pill-label';
    if (isDegraded) {
        labelSpan.textContent = 'Forked from a deleted chat';
    } else {
        labelSpan.textContent = 'Forked from ' + parentName;
    }
    pill.appendChild(labelSpan);

    if (isDegraded) {
        pill.setAttribute('aria-label', 'Forked from a deleted chat');
    } else {
        pill.setAttribute('type', 'button');
        pill.setAttribute('aria-label', 'Open the parent chat: ' + parentName);
        pill.setAttribute('title', 'Open the parent chat');
        if (onNavigate) {
            pill.addEventListener('click', function (ev) {
                if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
                if (ev && typeof ev.stopPropagation === 'function') ev.stopPropagation();
                try {
                    onNavigate(parentChatId);
                } catch (err) {
                    // Service-level failure surfaced to console; never bubbles
                    // a navigation exception into the renderer cycle.
                    // eslint-disable-next-line no-console
                    console.error('[ProvenancePill] onNavigate threw:', err);
                }
            });
        }
    }

    host.appendChild(pill);

    return {
        detach: function () {
            if (pill && pill.parentNode === host) {
                host.removeChild(pill);
            }
        },
    };
}

// Tear down any currently-mounted pill. Idempotent.
function _clearActive() {
    if (_activeHandle && typeof _activeHandle.detach === 'function') {
        try { _activeHandle.detach(); } catch (_) { /* swallow */ }
    }
    _activeHandle = null;
    const host = (typeof document !== 'undefined')
        ? document.getElementById(PILL_HOST_ID)
        : null;
    if (host) host.innerHTML = '';
}

// Fetch a chat file's history via /api/history?chat= -- the same surface the
// live history-poller uses. (S1b-f repair: the original /api/chat-history?file=
// endpoint NEVER existed server-side; this fetch had returned [] since birth,
// a717a55, masked by the fail-safe below.)
async function _fetchChatHistory(chatFile) {
    if (typeof fetch !== 'function' || typeof chatFile !== 'string' || !chatFile) {
        return [];
    }
    try {
        const url = '/api/history?chat=' + encodeURIComponent(chatFile) + '&_t=' + Date.now();
        const resp = await fetch(url, {
            headers: { 'Cache-Control': 'no-cache, no-store, must-revalidate', 'Pragma': 'no-cache' },
        });
        if (!resp.ok) return [];
        return unwrapChatEnvelope(await resp.json()).messages;
    } catch (_) {
        return [];
    }
}

// Inspect the first message of a chat history; if it is a fork_provenance
// sentinel, return { parentChatId }. Otherwise null. The sentinel is
// always the first array element per fork_engine.create_fork's contract.
function _readProvenance(history) {
    if (!Array.isArray(history) || history.length === 0) return null;
    const first = history[0];
    if (!first || typeof first !== 'object') return null;
    if (first.role !== FORK_PROVENANCE_ROLE) return null;
    const meta = first.metadata || {};
    const parentChatId = (typeof meta.parent_chat_id === 'string' && meta.parent_chat_id)
        ? meta.parent_chat_id
        : null;
    if (!parentChatId) return null;
    return { parentChatId: parentChatId };
}

// Top-level refresh -- called after every chat switch + on initial load.
// Reads the new chat's history, locates the fork_provenance sentinel if
// present, resolves the parent chat's display state against the supplied
// dropdown chat list, and mounts the appropriate pill variant. A chat
// that is not a fork (no sentinel) results in an empty host.
async function refresh(chatFile, opts) {
    _clearActive();
    if (typeof chatFile !== 'string' || !chatFile) return;

    const host = _getOrCreateHost();
    if (!host) return;

    const history = await _fetchChatHistory(chatFile);
    const provenance = _readProvenance(history);
    if (!provenance) {
        // Not a fork chat. Host stays empty.
        return;
    }

    const parentChatId = provenance.parentChatId;
    const availableChats = (opts && Array.isArray(opts.availableChats))
        ? opts.availableChats
        : ((typeof window !== 'undefined' && Array.isArray(window.availableChats))
            ? window.availableChats
            : []);
    const parentExists = availableChats.indexOf(parentChatId) !== -1;
    const parentName = parentExists ? _stripChatExtension(parentChatId) : null;
    const onNavigate = (opts && typeof opts.onNavigate === 'function')
        ? opts.onNavigate
        : (function (id) {
            // Default navigation: dispatch via window.switchChat (the
            // chat-list.js public surface). Defensive-typed so a test
            // harness that omits the global does not throw.
            if (typeof window !== 'undefined' && typeof window.switchChat === 'function') {
                window.switchChat(id);
            }
        });

    _activeHandle = mount(host, {
        parentChatId: parentChatId,
        parentChatName: parentName,
        onNavigate: onNavigate,
    });
}

export const ProvenancePill = {
    mount: mount,
    refresh: refresh,
    HOST_ID: PILL_HOST_ID,
    TESTID: PILL_TESTID,
};

// Browser-global shim mirrors the convention used by the existing
// rebuild-engine components (revert-preview-modal, message-affordances,
// etc.) for non-module script contexts.
if (typeof window !== 'undefined') {
    window.ProvenancePill = ProvenancePill;
}
