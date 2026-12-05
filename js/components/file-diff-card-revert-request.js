/**
 * file-diff-card-revert-request.js
 *
 * Request-body composition (carrying the card's tool_use_id from its host
 * tool-result block), POST dispatch, and server-sentence refusal rendering
 * for per-card Undo (cardrevert C2, C4).
 */

import {
    fdcReducedMotionAttr,
    fdcReducedMotionClass,
    fdcGetSessionId,
    fdcSetFooterHtml,
    fdcRenderLoadingSurface,
    fdcDispatchResponse,
} from './file-diff-card-revert-state.js';


function fdcEscapeReqHtml(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}


/**
 * Resolve the tool call id (`tool_use_id`) for a file-diff card:
 *   1. `options.toolUseId` string when explicitly supplied by a caller/test.
 *   2. Closest ancestor carrying `data-fdc-tool-use-id` or `data-tool-use-id`
 *      (stamped on `.trc-card` by `tool-result-card.js` during both live
 *      streaming and history reload).
 *   3. `''` when absent (older page/chat or standalone card -> server reverts
 *      the newest record as before).
 */
function fdcGetToolUseId(options, rootEl) {
    if (options && typeof options.toolUseId === 'string') {
        return options.toolUseId;
    }
    let node = rootEl;
    while (node && typeof node === 'object') {
        if (typeof node.getAttribute === 'function') {
            const direct = node.getAttribute('data-fdc-tool-use-id');
            if (typeof direct === 'string' && direct.length > 0) return direct;
            const hostId = node.getAttribute('data-tool-use-id');
            if (typeof hostId === 'string' && hostId.length > 0) return hostId;
        }
        node = node.parentNode || null;
    }
    return '';
}


function fdcBuildRevertRequestBody(rootEl, options) {
    const opts = options || {};
    const path = (rootEl && typeof rootEl.getAttribute === 'function')
        ? (rootEl.getAttribute('data-fdc-path') || '')
        : '';
    const sessionId = fdcGetSessionId(opts, rootEl);
    // Read the active chat from the global set by chat-list / chat-pane.
    // When absent or empty, send "" so the backend can skip ide_event
    // emission gracefully rather than omitting the field entirely.
    const chatFile = (typeof window !== 'undefined'
        && typeof window.currentChat === 'string'
        && window.currentChat.length > 0)
        ? window.currentChat
        : '';
    const toolUseId = fdcGetToolUseId(opts, rootEl);
    return JSON.stringify({
        session_id: sessionId,
        path: path,
        chat_file: chatFile,
        tool_use_id: toolUseId,
    });
}


function fdcRenderRefusalBlockHtml(messageText) {
    const safeMsg = fdcEscapeReqHtml(messageText);
    return ''
        + '<div class="fdc-revert-block' + fdcReducedMotionClass() + '" role="alert"'
        +      fdcReducedMotionAttr() + '>'
        +     '<div class="fdc-revert-block__icon" aria-hidden="true">&#x26A0;</div>'
        +     '<div class="fdc-revert-block__body">'
        +         '<div class="fdc-revert-block__heading">Revert blocked</div>'
        +         '<div class="fdc-revert-block__copy">' + safeMsg + '</div>'
        +     '</div>'
        +     '<button type="button"'
        +             ' class="fdc-revert-block__dismiss"'
        +             ' data-fdc-action="revert-dismiss-block">'
        +         'Dismiss'
        +     '</button>'
        + '</div>';
}


function fdcIsRefusalKind(kind) {
    return kind === 'later_change_first'
        || kind === 'hash_mismatch'
        || kind === 'ambiguous_root'
        || kind === 'outside_root_moved';
}


/**
 * Route a revert response onto the card footer. When a revert is refused and
 * the server supplies a sentence (`response.error`), show that sentence on
 * the card's block surface without dimming any card; when no server sentence
 * is supplied on `hash_mismatch`, fall back to `fdcDispatchResponse` (which
 * shows the card's own fixed basename copy as before).
 */
function fdcApplyRevertResponse(rootEl, footerEl, response) {
    const resp = response || {};
    const kind = typeof resp.kind === 'string' ? resp.kind : 'internal';
    const serverSentence = typeof resp.error === 'string' ? resp.error.trim() : '';
    if (fdcIsRefusalKind(kind) && serverSentence.length > 0) {
        fdcSetFooterHtml(footerEl, fdcRenderRefusalBlockHtml(serverSentence), 'block');
        return;
    }
    fdcDispatchResponse(rootEl, footerEl, resp);
}


function fdcCommitRevertRequest(rootEl, footerEl, options) {
    const opts = options || {};
    // Surface the loading state immediately, fire the POST, then dispatch on
    // the JSON response. Any network or parse error routes through the
    // generic-error surface without dimming any card.
    fdcSetFooterHtml(footerEl, fdcRenderLoadingSurface(), 'loading');
    const fetchImpl = (typeof opts.fetch === 'function')
        ? opts.fetch
        : (typeof fetch === 'function' ? fetch : null);
    if (fetchImpl === null) {
        fdcApplyRevertResponse(rootEl, footerEl, {
            kind: 'internal',
            error: 'No fetch implementation available in this runtime.',
        });
        return Promise.resolve();
    }
    const body = fdcBuildRevertRequestBody(rootEl, opts);
    return Promise.resolve(fetchImpl('/api/engine-rebuild/revert/last', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: body,
    })).then(function (resp) {
        if (resp && typeof resp.json === 'function') {
            return Promise.resolve(resp.json()).then(function (parsed) {
                fdcApplyRevertResponse(rootEl, footerEl, parsed || {
                    kind: 'internal',
                    error: 'Empty response body.',
                });
            });
        }
        fdcApplyRevertResponse(rootEl, footerEl, {
            kind: 'internal',
            error: 'Malformed response object.',
        });
    }).catch(function (err) {
        fdcApplyRevertResponse(rootEl, footerEl, {
            kind: 'internal',
            error: 'Network error: ' + (err && err.message ? err.message : 'unknown'),
        });
    });
}


export {
    fdcGetToolUseId,
    fdcBuildRevertRequestBody,
    fdcRenderRefusalBlockHtml,
    fdcApplyRevertResponse,
    fdcCommitRevertRequest,
};

if (typeof window !== 'undefined') {
    window.FileDiffCardRevertRequest = {
        fdcGetToolUseId:           fdcGetToolUseId,
        fdcBuildRevertRequestBody: fdcBuildRevertRequestBody,
        fdcRenderRefusalBlockHtml: fdcRenderRefusalBlockHtml,
        fdcApplyRevertResponse:    fdcApplyRevertResponse,
        fdcCommitRevertRequest:    fdcCommitRevertRequest,
    };
}
