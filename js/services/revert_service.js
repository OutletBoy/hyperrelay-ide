// js/services/revert_service.js
//
// RevertService -- thin orchestrator that bridges trigger surfaces (per-card
// button, per-message menu, edit-pencil, latest-turn shortcut) to the
// backend preview/execute endpoints for all four revert variants.
//
// Responsibility: construct the Preview modal in loading state, fetch the
// preview payload, wire Confirm/Cancel/Retry callbacks, dispatch the execute
// call, and emit a completion event on success. No business logic beyond
// modal lifecycle and HTTP transport.
//
// Public API (8 methods, one per scope x phase):
//   revertService.previewCardRevert(opId)
//   revertService.executeCardRevert(opId, confirmToken)
//   revertService.previewFork(messageIndex)
//   revertService.executeFork(messageIndex, confirmToken, editedContent?)
//   revertService.previewRewind(messageIndex)
//   revertService.executeRewind(messageIndex, confirmToken)
//   revertService.previewForkAndRewind(messageIndex)
//   revertService.executeForkAndRewind(messageIndex, confirmToken)
//
// All preview* methods open the modal and handle the full flow internally.
// All execute* methods are available as low-level escapes for consumers that
// need to call execute without going through the modal (e.g. test stubs).
//
// Sprint 12 Wave 2 Task 2.
//
// ---------------------------------------------------------------------------
// SPRINT 12.6 PHASE C TERRITORY MAP (Wave-1 parallel dispatch)
//
//   Slice 7 (Regenerate)  owns: regenerate() method body
//   Slice 8 (OG Revert)   owns: previewRewind() + executeRewind() method bodies
//                          and any new in-chat OG Revert persistent-pill
//                          mount hook this module exposes
//   Slice 9 (Fork)        owns: previewFork() + executeFork() method bodies
//                          and any new provenance-pill mount hook
//   Slice 10 (Fork+Rewind) owns: previewForkAndRewind() + executeForkAndRewind()
//                          (sequential after Slice 9 -- shared pill component)
//
//   ALL Phase C slices: do NOT modify shared concerns -- imports, the
//   RevertService class outline, executeCardRevert (legacy Sprint 12 Wave 1B),
//   the bottom-of-file singleton export, or any helper not explicitly named
//   in the slice's territory. Add new helpers only inside your method body
//   or in a new module under js/services/ if scope grows.
// ---------------------------------------------------------------------------

'use strict';

import { openActionRevert } from '../components/revert-modal-consumer.js';
// Sprint 12.5 Slice 2F-1 corrective: history refresh after regenerate so the
// chat re-renders from server truth (clears the discarded AI bubble before
// the new streaming bubble appears). Mirrors the Stable pipeline's pattern
// at js/features/time-travel/regenerate-message.js line 26 / 144-145.
import { pollHistory, resetLastHistoryFingerprint } from '../features/history-poller.js';

// Endpoints -- spec section 5.1 / engine-rebuild-revert.md PREVIEW_PATH +
// EXECUTE_PATH constants. Backend frozen; these strings must not drift.
const PREVIEW_ENDPOINT = '/api/engine-rebuild/revert/preview';
const EXECUTE_ENDPOINT = '/api/engine-rebuild/revert/execute';
// Sprint 12.6 Slice 9 -- single-round-trip fork endpoint.
// Phase C hotfix 2026-05-14: path moved under /revert/ prefix so it
// matches the dispatcher in server/routes/__init__.py:125.
const FORK_ENDPOINT = '/api/engine-rebuild/revert/fork';

// DOM CustomEvent name broadcast to document on successful execute. Consumers
// (per-card card list, message renderer, app.js) listen for this event to
// refresh visible state without a page reload.
const REVERT_COMPLETED_EVENT = 'revert-completed';

// Scope constants mirror the backend enum so call sites can use the service
// as the single source of truth rather than spelling out raw strings.
const SCOPE_CARD           = 'card';
const SCOPE_FORK           = 'fork';
const SCOPE_REWIND         = 'rewind';
const SCOPE_FORK_AND_REWIND = 'fork_and_rewind';

// Variant strings used when constructing RevertPreviewModal instances.
// These map scope -> modal variant name (the two enumerations overlap but
// are kept separate so the service does not depend on modal internals).
const SCOPE_TO_VARIANT = {
    [SCOPE_CARD]:            'card',
    [SCOPE_FORK]:            'fork',
    [SCOPE_REWIND]:          'rewind',
    [SCOPE_FORK_AND_REWIND]: 'fork_and_rewind',
};

// ---------------------------------------------------------------------------
// Internal helpers
// ---------------------------------------------------------------------------

// Resolves the session context (chat_file + session_id) needed for every revert
// POST body. The backend requires session_id to be a non-empty string; this
// function guarantees that invariant via a three-stage fallback chain:
//
//   Stage 1: window.activeAgenticSessionId (set by stream-controller.js at
//     session_start). Present and non-empty during and briefly after a stream.
//     Null/empty once the Rebuild engine's stream-controller clears it after
//     the turn completes.
//   Stage 2: The latest [data-fdc-session-id] DOM attribute on any file-diff
//     card rendered during the current stream (Hotfix-7 namespace; set by
//     file-diff-card.js renderHtml and persists in the DOM after the stream
//     ends). Used when Stage 1 is unavailable but FDC cards are present.
//   Stage 3: A stable per-chat sentinel ('chat:' + chatFile). Guarantees a
//     non-empty string when neither Stage 1 nor Stage 2 is available (e.g.,
//     chats with no file-diff cards, or fresh page loads). The backend accepts
//     any non-empty string for session_id -- the sentinel satisfies validation.
//
// window.currentChat: set by app.js syncLegacyGlobals() on every chat switch
//   (mirrors state.currentChat). Falls back to 'default.json' matching the
//   same default used in chat-pane.js and chat-switcher.js.
function _resolveSessionContext() {
    if (typeof window === 'undefined') {
        return { chatFile: '', sessionId: '' };
    }
    const chatFile = (typeof window.currentChat === 'string' && window.currentChat.trim())
        ? window.currentChat.trim()
        : 'default.json';

    // Stage 1: stream-controller global (set at session_start; clears after stream ends).
    let sessionId = (typeof window.activeAgenticSessionId === 'string' && window.activeAgenticSessionId)
        ? window.activeAgenticSessionId
        : '';

    // Stage 2: post-stream fallback -- latest FDC card carries session_id as a
    // data attribute (Hotfix-7 namespace); persists in DOM after stream ends.
    if (!sessionId && typeof document !== 'undefined') {
        const fdcs = document.querySelectorAll('[data-fdc-session-id]');
        if (fdcs.length) {
            const last = fdcs[fdcs.length - 1].getAttribute('data-fdc-session-id');
            if (typeof last === 'string' && last) sessionId = last;
        }
    }

    // Stage 3: per-chat sentinel -- guarantees a non-empty session_id when no
    // stream has run and no FDC cards are present. Backend accepts any non-empty
    // string; the sentinel satisfies validation without a live session reference.
    if (!sessionId) sessionId = 'chat:' + chatFile;

    return { chatFile, sessionId };
}

// POST JSON to the given endpoint. Returns a parsed JSON object on HTTP 2xx.
// Throws an Error with a { status, code, message } shape on non-2xx so
// callers can discriminate 409 stale_confirm_token from 5xx failures without
// parsing raw status codes at every call site.
async function _post(endpoint, body) {
    const response = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    });

    let parsed;
    try {
        parsed = await response.json();
    } catch (_) {
        parsed = { ok: false, code: 'parse_error', error: 'Server returned non-JSON response.' };
    }

    if (!response.ok) {
        const err = new Error(
            (parsed && parsed.error) ||
            `Server returned ${response.status} from ${endpoint}.`
        );
        err.status = response.status;
        err.code   = (parsed && parsed.code) || String(response.status);
        err.parsed = parsed;
        throw err;
    }

    return parsed;
}

// Sprint 12.6 Slice 9 -- anchor resolution helper.
//
// Given a chronological message index (as the kebab dispatcher hands us),
// return { messageId, text } where messageId is the persisted msg.id
// carried on the chat-message host as data-msg-id and text is the user-
// or assistant-visible body extracted from .msg-body (or the fallback
// .leading-relaxed for AI hosts). Returns null when the index does not
// resolve to a live host -- callers surface the gap as an error toast
// rather than POSTing a malformed body.
function _resolveAnchorFromIndex(messageIndex) {
    if (typeof document === 'undefined') return null;
    const container = document.getElementById('chat-history');
    if (!container) return null;
    const hosts = container.querySelectorAll('.chat-message');
    if (typeof messageIndex !== 'number' || messageIndex < 0 || messageIndex >= hosts.length) {
        return null;
    }
    const host = hosts[messageIndex];
    if (!host) return null;
    const messageId = host.getAttribute('data-msg-id') || '';
    if (!messageId) return null;
    // User hosts carry the body on .msg-body; AI hosts on .leading-relaxed
    // per history-poller's render templates. Probe both so the helper
    // works against either role uniformly.
    const bodyEl = host.querySelector('.msg-body') || host.querySelector('.leading-relaxed');
    const text = bodyEl
        ? ((bodyEl.innerText || bodyEl.textContent || '').trim())
        : '';
    return { messageId: messageId, text: text };
}

// Sprint 12.6 Slice 9 -- post-fork auto-switch + prompt-input seeding.
//
// Hands the new fork's id + anchor text to chat-list.js openForkChat()
// (the public surface added in this slice). openForkChat takes care of
// the chat-list refresh, the active-chat swap, the prompt-input seeding,
// AND the provenance pill refresh in a single ordered routine. The
// fallback path covers test harnesses that load revert_service without
// the chat-list module.
async function _openForkAndSeedPrompt(result, overrideText) {
    if (!result || typeof result.new_chat_id !== 'string' || !result.new_chat_id) return;
    const seedText = (typeof overrideText === 'string')
        ? overrideText
        : (typeof result.anchor_text === 'string' ? result.anchor_text : '');
    if (typeof window !== 'undefined' && typeof window.openForkChat === 'function') {
        await window.openForkChat(result.new_chat_id, seedText);
        return;
    }
    // Fallback: best-effort dropdown refresh + switch + prompt seed.
    // Tests that exercise executeFork in isolation can stub
    // window.openForkChat to intercept the call; production wires the
    // real chat-list.js implementation.
    if (typeof window !== 'undefined' && typeof window.loadChatList === 'function') {
        try { await window.loadChatList(); } catch (_) { /* swallow */ }
    }
    if (typeof window !== 'undefined' && typeof window.switchChat === 'function') {
        try { await window.switchChat(result.new_chat_id); } catch (_) { /* swallow */ }
    }
    if (typeof document !== 'undefined') {
        const input = document.getElementById('prompt-input');
        if (input) {
            input.value = seedText;
            input.focus();
            if (typeof input.setSelectionRange === 'function') {
                const end = seedText.length;
                try { input.setSelectionRange(end, end); } catch (_) { /* swallow */ }
            }
        }
    }
}

// Show a modal when role assignments were reset after a revert
function _showRoleResetModal(modelNames) {
    if (!window.modalShell) return;
    var body = document.createElement('div');
    body.style.cssText = 'font-size:13px;color:var(--zinc-300);line-height:1.6;';
    var p = document.createElement('p');
    p.textContent = 'The following model(s) had their role reset to Pin-Pals (default) because the reverted/deleted role no longer exists:';
    body.appendChild(p);
    var list = document.createElement('ul');
    list.style.cssText = 'margin:8px 0 0 16px;padding:0;';
    modelNames.forEach(function (name) {
        var li = document.createElement('li');
        li.style.cssText = 'color:var(--zinc-200);font-family:var(--mono);font-size:12px;margin:4px 0;';
        li.textContent = name;
        list.appendChild(li);
    });
    body.appendChild(list);
    var footer = document.createElement('div');
    footer.style.cssText = 'display:flex;justify-content:flex-end;';
    var okBtn = document.createElement('button');
    okBtn.className = 'btn btn-sm';
    okBtn.textContent = 'OK';
    okBtn.addEventListener('click', function () { window.modalShell.close(); });
    footer.appendChild(okBtn);
    window.modalShell.open({
        title: 'Role Assignments Updated',
        eyebrow: 'info',
        body: body,
        footer: footer,
        closeOnEsc: true,
        closeOnScrim: true,
    });
}

// S6c -- compute the reason-NEUTRAL post-execute result line from the S6b
// drift-protection wire fields. The kept count is read from the
// `skipped_drifted` LIST (the authoritative protected-set signal), NOT from
// `outcomes`: a post-fix drift `outcomes` entry is byte-identical to a
// genuine-failure entry (S6b spec section 8), so `outcomes` cannot tell a
// kept-drift apart from a real failure. The execute wire carries NO per-file
// reason (FileSkippedDrifted.reason is a single constant), so the result is
// reason-NEUTRAL ("left unchanged") -- never "your edits preserved", which
// would mislabel a kept binary or a user-deleted file (S6c spec section 4).
// The per-cause "you edited this" wording lives ONLY on the preview rows
// (file-list.js owns it), where skip_reason is computed per-file.
function _computeRevertResultSummary(result) {
    const keptCount = Array.isArray(result && result.skipped_drifted)
        ? result.skipped_drifted.length
        : ((result && result.skipped_drifted_count) || 0);
    const revertedCount = (result && result.reverted_count) || 0;
    return keptCount > 0
        ? 'Reverted ' + revertedCount + ', kept ' + keptCount + ' -- left unchanged'
        : 'Reverted ' + revertedCount;
}

// Emit the global completion event so downstream surfaces (card list,
// message renderer) can refresh without tight coupling to this service.
function _emitCompletion(scope, detail) {
    if (typeof document === 'undefined') return;
    const safeDetail = detail || {};
    // S6c -- post-execute ground truth: the kept (drift-protected) count read
    // from the skipped_drifted LIST (authoritative), with the scalar count as
    // the fallback when the list is absent on the wire.
    const keptCount = Array.isArray(safeDetail.skipped_drifted)
        ? safeDetail.skipped_drifted.length
        : (safeDetail.skipped_drifted_count || 0);
    const ev = new CustomEvent(REVERT_COMPLETED_EVENT, {
        bubbles: true,
        detail: {
            scope,
            ide_event_id:      safeDetail.ide_event_id      || null,
            new_history_length: safeDetail.new_history_length != null ? safeDetail.new_history_length : null,
            reverted_count:    safeDetail.reverted_count    != null ? safeDetail.reverted_count    : 0,
            // S6c -- kept count + the reason-NEUTRAL result line so any
            // completion consumer surfaces "Reverted N, kept M -- left
            // unchanged" without re-deriving the LIST-vs-outcomes rule.
            kept_count:        keptCount,
            result_summary:    _computeRevertResultSummary(safeDetail),
        },
    });
    document.dispatchEvent(ev);
}

// ---------------------------------------------------------------------------
// RevertService class
// ---------------------------------------------------------------------------

class RevertService {
    constructor() {
        // No instance state across calls -- each preview flow owns its own
        // modal + ephemeral confirm_token. Multiple concurrent flows each
        // construct their own modal independently (last-one-wins UX on screen
        // because all modals share the same z-index tier; the user can dismiss
        // one before the other resolves). This keeps the service stateless and
        // avoids a singleton-modal anti-pattern where a second concurrent
        // preview call would reset the first user's in-flight confirmation.
        //
        // See Design Decisions in the companion guide for rationale.
    }

    // -----------------------------------------------------------------------
    // Public API -- card scope
    // -----------------------------------------------------------------------

    // Opens the Preview modal for a per-card revert (Variant 4). Handles the
    // full modal lifecycle: loading -> ready -> confirm -> execute -> complete.
    // Returns a Promise that resolves when the flow ends (confirm OR cancel).
    //
    // opId -- EditLog operation id for the single file operation to preview.
    previewCardRevert(opId) {
        const { chatFile, sessionId } = _resolveSessionContext();
        return this._previewAndExecute(SCOPE_CARD, { card_op_id: opId, chat_file: chatFile, session_id: sessionId });
    }

    // Low-level execute for per-card scope. Callers that manage the modal
    // themselves (or bypass the modal entirely in tests) can call this
    // directly with a previously-issued confirm_token.
    //
    // Returns the raw RevertExecuteResponse object.
    async executeCardRevert(opId, confirmToken) {
        const { chatFile, sessionId } = _resolveSessionContext();
        return _post(EXECUTE_ENDPOINT, {
            scope:         SCOPE_CARD,
            card_op_id:    opId,
            chat_file:     chatFile,
            session_id:    sessionId,
            confirm_token: confirmToken,
        });
    }

    // -----------------------------------------------------------------------
    // Public API -- fork scope (Sprint 12.6 Slice 9)
    // -----------------------------------------------------------------------
    //
    // Spec section 4.5 (Fork modal) + section 5.2 (provenance pill) +
    // section 7 (fork creation model) + section 11 (anchor text auto-
    // populate) governs the end-to-end flow:
    //
    //   1. Resolve the anchor message id + anchor text from the chat-history
    //      DOM at messageIndex (the persisted msg.id is carried on the host
    //      element as data-msg-id; the text body lives inside .msg-body).
    //   2. Open the shared RevertPreviewModal in MODE_ACTION with
    //      action="Fork" + { anchorText } (Slice 5 component; the anchor-
    //      text section renders inline so the user previews the body that
    //      will land in the fork's prompt input).
    //   3. On confirm: POST /api/engine-rebuild/fork {parent_chat_id,
    //      anchor_message_id} -- the Slice 9 backend route which composes
    //      fork_engine.create_fork (Slice 3 sealed). The route returns
    //      { new_chat_id, new_chat_name, anchor_text, parent_chat_id }.
    //   4. Hand the fork id + anchor text to chat-list.js openForkChat()
    //      which refreshes the dropdown, switches the active chat, and
    //      seeds the prompt input. The provenance pill is mounted by the
    //      ProvenancePill.refresh() hook chained inside that same call.
    //   5. Toast "Forked to <new_chat_name>" so the user observes success
    //      without watching the dropdown indicator.
    //
    // The legacy at_message_index / preview / execute pipeline is no longer
    // exercised for the Fork scope -- the new /fork route is a single round-
    // trip that creates the new chat atomically. confirm_token is unused on
    // this path; the modal's MODE_ACTION state machine surfaces the same
    // pre-commit confirmation gate per spec section 4.7.

    // Open the action-mode Fork modal for the host at messageIndex. Returns
    // a Promise that resolves when the flow ends (confirm OR cancel).
    previewFork(messageIndex) {
        return new Promise((resolve) => {
            // Anchor resolution: locate the message DOM node at the supplied
            // chronological index. Mirrors the convention used by every
            // other revert_service public method (computeMessageIndex in
            // message-affordances.js uses the identical chat-message
            // querySelectorAll walk).
            const anchor = _resolveAnchorFromIndex(messageIndex);
            if (!anchor) {
                if (typeof window !== 'undefined' && typeof window.showToast === 'function') {
                    window.showToast('Fork failed: could not locate the selected message.', 'error');
                }
                resolve({ outcome: 'cancelled' });
                return;
            }

            const handle = openActionRevert({
                action: 'Fork',
                payload: { anchorText: anchor.text },
                onConfirm: () => _handleConfirm(),
                onCancel:  () => _handleCancel(),
            });

            async function _handleConfirm() {
                handle.setExecuting();
                try {
                    const { chatFile } = _resolveSessionContext();
                    const result = await _post(FORK_ENDPOINT, {
                        parent_chat_id:    chatFile,
                        anchor_message_id: anchor.messageId,
                    });
                    handle.close();
                    await _openForkAndSeedPrompt(result);
                    if (typeof window !== 'undefined' && typeof window.showToast === 'function') {
                        const name = (result && typeof result.new_chat_name === 'string')
                            ? result.new_chat_name
                            : 'new chat';
                        window.showToast('Forked to ' + name + '.', 'success');
                    }
                    resolve({ outcome: 'confirmed', result });
                } catch (err) {
                    const msg = (err && err.message) ||
                        'Fork failed. The server could not create the fork chat.';
                    handle.setError(msg);
                }
            }

            function _handleCancel() {
                handle.close();
                resolve({ outcome: 'cancelled' });
            }
        });
    }

    // Low-level execute escape for callers that drive the modal externally
    // (test stubs, future programmatic fork triggers). Performs the POST
    // /fork round-trip and the auto-switch + anchor-text seeding; does NOT
    // open the modal. editedContent overrides the server-returned
    // anchor_text when supplied (so a caller that ran the modal with an
    // edit affordance can seed the user-modified version).
    async executeFork(messageIndex, _confirmToken, editedContent) {
        const anchor = _resolveAnchorFromIndex(messageIndex);
        if (!anchor) {
            throw new Error('executeFork: could not locate the selected message at index ' + messageIndex);
        }
        const { chatFile } = _resolveSessionContext();
        const result = await _post(FORK_ENDPOINT, {
            parent_chat_id:    chatFile,
            anchor_message_id: anchor.messageId,
        });
        const overrideText = (typeof editedContent === 'string') ? editedContent : null;
        await _openForkAndSeedPrompt(result, overrideText);
        return result;
    }

    // -----------------------------------------------------------------------
    // Public API -- rewind scope
    // -----------------------------------------------------------------------

    // Opens the OG Revert (Sprint 12.6 Slice 8) action modal.
    //
    // Differs from the Sprint 12.5 _previewAndExecute orchestrator in three
    // ways: (1) constructs RevertPreviewModal in MODE_ACTION with the
    // 'OG Revert' action profile so the modal renders the action-mode
    // body (declaration + file-list slot + anchor-text preview + cannot-undo
    // warning) instead of the legacy variant payload; (2) injects the
    // Slice 6 file-list component into the modal's file-list slot via
    // setFileListNode after the preview lands; (3) on successful execute,
    // mounts the in-chat OG Revert pill at the rewind anchor and copies
    // the anchor message's text into the prompt input per spec section 11
    // auto-populate.
    //
    // messageIndex -- zero-based chronological index of the anchor message.
    // Returns a Promise that resolves to { outcome, result? } where outcome
    // is 'confirmed' (with raw execute response in result) or 'cancelled'.
    previewRewind(messageIndex) {
        const { chatFile, sessionId } = _resolveSessionContext();

        // Capture anchor host + body text BEFORE the modal opens so the
        // post-success pill mount and the input auto-populate see DOM
        // state from BEFORE the truncation poll updates the chat.
        //
        // Phase C hotfix 2026-05-14: these two helpers were originally
        // declared INSIDE the Promise executor below, but the calls here
        // sit OUTSIDE that executor -- producing a ReferenceError that
        // swallowed the OG Revert click silently. Function declarations
        // are hoisted within their enclosing function scope, so moving
        // them to previewRewind's body (before the Promise) makes them
        // reachable from both the pre-Promise setup AND the Promise body
        // via closure. Phase C territory marker is preserved: helpers
        // remain inside the method body, not at module scope.
        function _findAnchorElement(idx) {
            if (typeof document === 'undefined') return null;
            const container = document.getElementById('chat-history');
            if (!container) return null;
            const rows = container.querySelectorAll('.chat-message');
            if (!Number.isFinite(idx) || idx < 0 || idx >= rows.length) return null;
            return rows[idx];
        }
        function _extractAnchorText(el) {
            if (!el || typeof el.querySelector !== 'function') return '';
            // User hosts carry the body on .msg-body; AI hosts on
            // .leading-relaxed -- per history-poller's render templates and
            // _resolveAnchorFromIndex's probe order. Probe both so OG Revert
            // on a user message (the spec section 3.1 primary-pill anchor)
            // extracts the prompt body rather than falling through to the
            // entire row's textContent (which would pull in affordance
            // chrome labels like "OG Revert" / kebab item names).
            const body = el.querySelector('.msg-body')
                || el.querySelector('.leading-relaxed');
            if (!body) return '';
            const raw = (body.innerText || body.textContent || '');
            return raw.trim();
        }
        const anchorEl = _findAnchorElement(messageIndex);
        const anchorText = _extractAnchorText(anchorEl);
        const isUserAnchor = !!(
            anchorEl && (
                (anchorEl.dataset && anchorEl.dataset.role === 'user') ||
                (anchorEl.classList && anchorEl.classList.contains('user-msg'))
            )
        );
        const laterCount = (window.MessageActions
            && typeof window.MessageActions.laterMessageCount === 'function')
            ? window.MessageActions.laterMessageCount(anchorEl)
            : 0;
        const actionDeclaration = (window.MessageActions
            && typeof window.MessageActions.rewindPreviewDeclaration === 'function')
            ? window.MessageActions.rewindPreviewDeclaration(
                isUserAnchor ? 'message' : 'reply', laterCount)
            : '';
        const extraWarnings = [];
        if (window.MessageActions && typeof window.MessageActions.mutationWarning === 'function'
            && window.TurnRevertScope && typeof window.TurnRevertScope.turnMutationTier === 'function'
            && anchorEl) {
            const warn = window.MessageActions.mutationWarning(
                window.TurnRevertScope.turnMutationTier(anchorEl));
            if (warn) extraWarnings.push(warn);
        }
        if (window.MessageActions && typeof window.MessageActions.heartbeatPinWarning === 'function'
            && anchorEl) {
            const pinWarn = window.MessageActions.heartbeatPinWarning(anchorEl);
            if (pinWarn) extraWarnings.push(pinWarn);
        }
        const fullDeclaration = extraWarnings.length
            ? actionDeclaration + ' ' + extraWarnings.join(' ')
            : actionDeclaration;
        // BUG-3-prime: read the persistent msg.id from the DOM host so the
        // backend resolves the raw chat-file index server-side, unaffected by
        // any display-layer filtering (e.g. ide_event rows hidden in the DOM).
        const anchorMessageId = (anchorEl && anchorEl.dataset && anchorEl.dataset.msgId) || '';

        // Dynamic imports keep this slice's method body free of new
        // top-of-file import statements (Phase C territory marker holds
        // imports as a shared concern). Module load failures degrade to
        // a soft no-op for the affected surface rather than blocking the
        // revert flow itself.
        const pillModulePromise = import('../components/og-revert-pill.js').catch(() => null);
        const fileListModulePromise = import('../components/file-list.js').catch(() => null);

        const previewBody = {
            scope: SCOPE_REWIND,
            anchor_message_id: anchorMessageId,
            chat_file: chatFile,
            session_id: sessionId,
        };
        const cannotUndoText = 'This action cannot be undone.';

        return new Promise((resolve) => {
            let currentToken = null;

            const handle = openActionRevert({
                action: 'OG Revert',
                payload: null,
                onConfirm: () => _handleConfirm(),
                onCancel: () => _handleCancel(),
                onRetry: () => _fetchPreview(),
            });

            async function _fetchPreview() {
                try {
                    const data = await _post(PREVIEW_ENDPOINT, previewBody);
                    currentToken = data.confirm_token || null;
                    const fileRecords = _affectedFilesToFileRevertRecords(data.affected_files);
                    const fileListModule = await fileListModulePromise;
                    if (fileListModule && typeof fileListModule.renderFileList === 'function') {
                        const listRoot = fileListModule.renderFileList(fileRecords, {});
                        if (typeof fileListModule.attachFileListListeners === 'function') {
                            fileListModule.attachFileListListeners(listRoot);
                        }
                        handle.setFileListNode(listRoot);
                    }
                    handle.setPayload({
                        anchorText: anchorText,
                        cannotUndoText: cannotUndoText,
                        actionDeclaration: fullDeclaration,
                    });
                } catch (err) {
                    const msg = (err && err.message) ||
                        'Preview failed. Check the connection and try again.';
                    handle.setError(msg);
                }
            }

            async function _handleConfirm() {
                handle.setExecuting();

                let freshToken = null;
                try {
                    const freshData = await _post(PREVIEW_ENDPOINT, previewBody);
                    freshToken = freshData.confirm_token || null;
                } catch (err) {
                    const msg = (err && err.message) ||
                        'Preview failed. Check the connection and try again.';
                    handle.setError(msg);
                    return;
                }
                if (!freshToken) {
                    handle.setError('Session token missing. Please retry the preview.');
                    return;
                }
                currentToken = freshToken;

                let result;
                try {
                    result = await _post(EXECUTE_ENDPOINT, {
                        ...previewBody,
                        confirm_token: currentToken,
                    });
                } catch (err) {
                    if (err && err.status === 409 && err.code === 'stale_confirm_token') {
                        await _fetchPreview();
                        return;
                    }
                    const msg = (err && err.message) ||
                        'Action failed. The server could not complete the revert.';
                    handle.setError(msg);
                    return;
                }

                _emitCompletion(SCOPE_REWIND, result);
                handle.close();

                // Post-success side effects -- best-effort; failure to mount
                // the pill or to repopulate the input does NOT cause the
                // revert to be considered failed (the server-side state has
                // already been committed by this point).
                const revertedCount = (result && result.reverted_count) || 0;
                // Track-3 S6c (AC6): surface "kept M" on the pill. Read the kept
                // count from the authoritative skipped_drifted LIST (S6b), not
                // outcomes (a post-fix drift outcome is byte-identical to a
                // genuine failure -- S6b section 8); fall back to the scalar
                // skipped_drifted_count only when the list is absent.
                const keptCount = Array.isArray(result && result.skipped_drifted)
                    ? result.skipped_drifted.length
                    : ((result && result.skipped_drifted_count) || 0);
                const completedAt = new Date().toISOString();
                const pillModule = await pillModulePromise;
                if (pillModule && pillModule.OGRevertPill
                    && typeof pillModule.OGRevertPill.mount === 'function'
                    && anchorEl) {
                    try {
                        pillModule.OGRevertPill.mount(anchorEl, {
                            revertedCount,
                            keptCount,
                            timestamp: completedAt,
                        });
                    } catch (_) {
                        // Pill mount is best-effort; skip on failure.
                    }
                }
                // Sprint 12.7 HOTFIX-epsilon (LA directive 2026-05-21):
                // Only seed the prompt input when the revert anchor is a USER
                // message. AI-anchor reverts (handoff-chain undo) leave the
                // input blank -- the user didn't author the AI text, so
                // pre-filling it as a draft is unhelpful. Detection: prefer
                // data-role attr (HOTFIX-beta+ buildTurnShell markup); fall
                // back to legacy .user-msg class for any un-migrated emission
                // surfaces (relay-orchestrator / external-stream / etc.).
                const isUserAnchor = !!(
                    anchorEl && (
                        (anchorEl.dataset && anchorEl.dataset.role === 'user') ||
                        (anchorEl.classList && anchorEl.classList.contains('user-msg'))
                    )
                );
                if (isUserAnchor) {
                    _populatePromptInput(anchorText);
                }

                // Show role-reset notification if any models were affected
                if (result && Array.isArray(result.role_reset_models) && result.role_reset_models.length > 0) {
                    _showRoleResetModal(result.role_reset_models);
                }

                resolve({ outcome: 'confirmed', result });
            }

            function _handleCancel() {
                handle.close();
                resolve({ outcome: 'cancelled' });
            }

            // -- Method-local helpers (kept inside the body per the Phase
            //    C territory marker -- new module-level helpers would be
            //    a shared-concern modification) --
            //
            // _findAnchorElement + _extractAnchorText moved to the outer
            // previewRewind scope at the top of the method per the Phase C
            // hotfix 2026-05-14; the remaining helpers below are only
            // referenced inside this Promise body and stay scoped here.

            function _affectedFilesToFileRevertRecords(affected) {
                if (!Array.isArray(affected)) return [];
                return affected.map(function transform(entry) {
                    const path = (entry && typeof entry.path === 'string')
                        ? entry.path : '(unknown)';
                    const netAction = (entry && entry.net_action) || 'restore';
                    const diffStats = (entry && entry.diff_stats)
                        ? entry.diff_stats : { added: 0, removed: 0 };
                    // role_changes carries per-role detail for roles.json so
                    // the modal can render "ROLE: <name> -- DELETE" sub-rows
                    // instead of a bare line-diff for the whole file.
                    const roleChanges = (entry && Array.isArray(entry.role_changes))
                        ? entry.role_changes : null;
                    if (netAction === 'delete') {
                        return {
                            path,
                            status: 'revertable',
                            action: 'delete',
                            label: '[created]',
                            diff_stats: diffStats,
                            role_changes: roleChanges,
                            // S6c -- carry the preview drift-skip annotation
                            // from the backend net_action entry so file-list.js
                            // can render a "Keep -- <reason>" row.
                            will_skip: !!(entry && entry.will_skip),
                            skip_reason: (entry && entry.skip_reason) || null,
                        };
                    }
                    return {
                        path,
                        status: 'revertable',
                        action: 'restore',
                        label: null,
                        diff_stats: diffStats,
                        role_changes: roleChanges,
                        // S6c -- carry the preview drift-skip annotation (see above).
                        will_skip: !!(entry && entry.will_skip),
                        skip_reason: (entry && entry.skip_reason) || null,
                    };
                });
            }

            function _populatePromptInput(text) {
                if (typeof document === 'undefined') return;
                const input = document.getElementById('prompt-input');
                if (!input) return;
                // Silent overwrite of any existing draft per spec section
                // 11.2 -- the modal pre-disclosed the move; the user opted
                // in by confirming. No toast, no clipboard save.
                const safeText = typeof text === 'string' ? text : '';
                // Rehydrate '@<file>' tokens into the same atomic .at-mention
                // chip the autocomplete dropdown creates, so the pre-filled
                // draft round-trips through the identical send-time
                // representation instead of leaving mentions as inert text
                // (2026-07-21 bug fix -- mirrors the revert-to-message.js seam).
                if (input.id === 'prompt-input' && typeof window !== 'undefined' &&
                    typeof window.setComposerTextWithAtMentions === 'function') {
                    window.setComposerTextWithAtMentions(safeText);
                } else {
                    input.value = safeText;
                }
                if (typeof input.focus === 'function') {
                    try { input.focus(); } catch (_) { /* detached */ }
                }
                if (typeof input.setSelectionRange === 'function') {
                    try {
                        input.setSelectionRange(safeText.length, safeText.length);
                    } catch (_) { /* not a text input element */ }
                } else if (typeof window !== 'undefined' && typeof window.setComposerCursorOffset === 'function' &&
                    typeof window.getComposerText === 'function') {
                    try {
                        window.setComposerCursorOffset(window.getComposerText().length);
                    } catch (_) { /* detached */ }
                }
            }

            _fetchPreview();
        });
    }

    // Low-level execute for the OG Revert (rewind) scope. The modal-driven
    // path in previewRewind handles execute internally; this method is the
    // narrow escape hatch for callers that manage the modal themselves
    // (test stubs, future automation surfaces).
    async executeRewind(messageIndex, confirmToken) {
        const { chatFile, sessionId } = _resolveSessionContext();
        // BUG-3-prime: resolve persistent message id from the DOM host so the
        // backend uses the raw chat-file index regardless of ide_event filtering.
        const anchor = _resolveAnchorFromIndex(messageIndex);
        const anchorMessageId = (anchor && anchor.messageId) || '';
        return _post(EXECUTE_ENDPOINT, {
            scope:             SCOPE_REWIND,
            anchor_message_id: anchorMessageId,
            chat_file:         chatFile,
            session_id:        sessionId,
            confirm_token:     confirmToken,
        });
    }

    // -----------------------------------------------------------------------
    // Public API -- fork_and_rewind scope (Sprint 12.6 Slice 10)
    // -----------------------------------------------------------------------
    //
    // Spec section 4.4 (Fork+Rewind modal) + section 5.2 (provenance
    // pill in the new chat) + section 5.3 (original-chat warning pill)
    // + section 7 (fork creation model) + section 8 (revert algorithm)
    // + section 11 (anchor-text auto-populate) + section 12.9 (atomic
    // uninterruptible execute) govern the end-to-end flow:
    //
    //   1. Resolve the anchor (msg id + body text + DOM host) from the
    //      chat-history at messageIndex BEFORE any modal opens so the
    //      post-success warning-pill mount sees pre-switch DOM state.
    //   2. POST /api/engine-rebuild/revert/preview with scope=
    //      fork_and_rewind to load the diff preview (file list,
    //      non-revertable footer, already-reverted footer) and issue
    //      a single-use confirm_token.
    //   3. Mount the MODE_ACTION modal in action="Fork+Rewind" with the
    //      payload { anchorText, cannotUndoText } so the Slice 5
    //      action-mode payload renders declaration + file-list slot +
    //      anchor-text preview + cannot-undo warning.
    //   4. Inject the Slice 6 file-list into the slot via setFileListNode.
    //   5. On Confirm: flip the modal to executing state and POST
    //      /api/engine-rebuild/fork-and-rewind {parent_chat_id,
    //      anchor_message_id, session_id, chat_file, at_message_index,
    //      confirm_token}. The backend runs the cross-axis atomic
    //      transaction (file revert + fork creation + ide_event row)
    //      under one batch lock.
    //   6. On 200 OK:
    //        a. Mount ForkRewindWarningPill at the captured anchor host
    //           in the parent chat (still the active chat at this point).
    //        b. Hand the fork id + anchor_text to chat-list openForkChat
    //           which auto-switches to the new fork chat + seeds the
    //           prompt input. The ProvenancePill.refresh hook chained
    //           inside that routine renders the provenance pill in the
    //           new chat with no additional work here.
    //        c. Toast "Forked to <new_chat_name>" so the user observes
    //           success without watching the dropdown indicator.
    //   7. On error: 409 stale_confirm_token cycles back to a fresh
    //      preview; 500 partial_state surfaces an error message naming
    //      the partial state (file revert landed, fork creation did
    //      not); any other 4xx/5xx surfaces a generic error with Retry.
    //
    // §9 awareness: the file is over the hard ceiling so this slice
    // keeps additions inline. No module-level helpers are added; all
    // new behavior lives inside the two method bodies (Phase C
    // territory marker BINDING). Dynamic imports for the new pill and
    // the Slice 6 file-list keep the static import block untouched.

    previewForkAndRewind(messageIndex) {
        const { chatFile, sessionId } = _resolveSessionContext();

        // Endpoint URL local to the method body because the Phase C
        // territory marker scopes Slice 10 ownership to these two
        // method bodies only; the module-level endpoint constants
        // (PREVIEW_ENDPOINT / EXECUTE_ENDPOINT / FORK_ENDPOINT) sit in
        // shared territory and stay untouched. Slice 7's regenerate()
        // uses the same inline-constant pattern.
        // Phase C hotfix 2026-05-14: under /revert/ prefix for dispatcher match.
        const FORK_AND_REWIND_ENDPOINT = '/api/engine-rebuild/revert/fork-and-rewind';

        // Capture anchor msg id + text + DOM host BEFORE the modal mounts.
        // The post-success warning-pill mount needs the parent-chat DOM
        // host BEFORE the chat-switcher swaps innerHTML to the fork.
        const anchor = _resolveAnchorFromIndex(messageIndex);
        if (!anchor) {
            if (typeof window !== 'undefined' && typeof window.showToast === 'function') {
                window.showToast('Fork+Rewind failed: could not locate the selected message.', 'error');
            }
            return Promise.resolve({ outcome: 'cancelled' });
        }
        const anchorHost = (function _findAnchorHost(idx) {
            if (typeof document === 'undefined') return null;
            const container = document.getElementById('chat-history');
            if (!container) return null;
            const rows = container.querySelectorAll('.chat-message');
            if (!Number.isFinite(idx) || idx < 0 || idx >= rows.length) return null;
            return rows[idx];
        })(messageIndex);

        // Module loads kept lazy so the static import block at the top of
        // this file stays untouched per the Phase C territory marker. A
        // module-load failure degrades to a soft no-op for that surface
        // rather than blocking the transaction.
        const pillModulePromise = import('../components/fork-rewind-warning-pill.js').catch(() => null);
        const fileListModulePromise = import('../components/file-list.js').catch(() => null);

        // Slice 5 CQ resolution -- the ACTION_CONFIGS["Fork+Rewind"]
        // actionDeclaration already carries "Code revert CANNOT be
        // undone." so the cannotUndo section's default "This action
        // cannot be undone." would double-warn. Override the slot with
        // COMPLEMENTARY information (warning marker in the original
        // chat) so the two lines convey different facts.
        const cannotUndoText =
            'Files reverted by Fork+Rewind cannot be restored. The original chat is preserved at the anchor with a warning marker.';

        const previewBody = {
            scope: SCOPE_FORK_AND_REWIND,
            anchor_message_id: anchor.messageId,
            chat_file: chatFile,
            session_id: sessionId,
        };

        return new Promise((resolve) => {
            let currentToken = null;

            const handle = openActionRevert({
                action: 'Fork+Rewind',
                payload: null,
                onConfirm: () => _handleConfirm(),
                onCancel: () => _handleCancel(),
                onRetry: () => _fetchPreview(),
            });

            async function _fetchPreview() {
                try {
                    const data = await _post(PREVIEW_ENDPOINT, previewBody);
                    currentToken = data.confirm_token || null;
                    if (!currentToken) {
                        handle.setError('Preview returned no confirmation token. Retry to refresh.');
                        return;
                    }
                    const fileRecords = (function _affectedToRecords(affected) {
                        if (!Array.isArray(affected)) return [];
                        return affected.map(function _transform(entry) {
                            const path = (entry && typeof entry.path === 'string') ? entry.path : '(unknown)';
                            const netAction = (entry && entry.net_action) || 'restore';
                            const diffStats = (entry && entry.diff_stats) ? entry.diff_stats : { added: 0, removed: 0 };
                            // S6c -- thread the preview drift-skip annotation so the
                            // fork_and_rewind preview renders "Keep -- <reason>" rows too.
                            if (netAction === 'delete') {
                                return { path, status: 'revertable', action: 'delete', label: '[created]', diff_stats: diffStats, will_skip: !!(entry && entry.will_skip), skip_reason: (entry && entry.skip_reason) || null };
                            }
                            return { path, status: 'revertable', action: 'restore', label: null, diff_stats: diffStats, will_skip: !!(entry && entry.will_skip), skip_reason: (entry && entry.skip_reason) || null };
                        });
                    })(data && data.affected_files);

                    const fileListModule = await fileListModulePromise;
                    if (fileListModule && typeof fileListModule.renderFileList === 'function') {
                        const listRoot = fileListModule.renderFileList(fileRecords, {});
                        if (typeof fileListModule.attachFileListListeners === 'function') {
                            fileListModule.attachFileListListeners(listRoot);
                        }
                        handle.setFileListNode(listRoot);
                    }
                    handle.setPayload({ anchorText: anchor.text, cannotUndoText });
                } catch (err) {
                    const msg = (err && err.message) ||
                        'Preview failed. Check the connection and try again.';
                    handle.setError(msg);
                }
            }

            async function _handleConfirm() {
                if (!currentToken) {
                    handle.setError('Confirmation token is missing. Retry to refresh.');
                    return;
                }
                handle.setExecuting();

                let freshToken = null;
                try {
                    const freshData = await _post(PREVIEW_ENDPOINT, previewBody);
                    freshToken = freshData.confirm_token || null;
                } catch (err) {
                    const msg = (err && err.message) ||
                        'Preview failed. Check the connection and try again.';
                    handle.setError(msg);
                    return;
                }
                if (!freshToken) {
                    handle.setError('Session token missing. Please retry the preview.');
                    return;
                }
                currentToken = freshToken;

                let result;
                try {
                    result = await _post(FORK_AND_REWIND_ENDPOINT, {
                        parent_chat_id: chatFile,
                        anchor_message_id: anchor.messageId,
                        session_id: sessionId,
                        chat_file: chatFile,
                        confirm_token: currentToken,
                    });
                } catch (err) {
                    if (err && err.status === 409 && err.code === 'stale_confirm_token') {
                        // Cycle back to fresh preview so the user can
                        // re-confirm against a new token.
                        await _fetchPreview();
                        return;
                    }
                    if (err && err.status === 500 && err.code === 'partial_state') {
                        // The file revert axis landed but the fork axis
                        // failed. The user's workspace is at the rolled-
                        // back state without a fork chat. Surface the
                        // partial state explicitly so the user can decide
                        // to retry the fork side or accept the OG-Revert-
                        // equivalent outcome.
                        const partial = (err && err.parsed) || {};
                        const reason = (partial.fork_failed && String(partial.fork_failed)) || 'unknown';
                        handle.setError(
                            'Files were reverted, but the new fork could not be created (' +
                            reason + '). The original chat is intact.'
                        );
                        return;
                    }
                    const msg = (err && err.message) ||
                        'Fork+Rewind failed. The server could not complete the transaction.';
                    handle.setError(msg);
                    return;
                }

                _emitCompletion(SCOPE_FORK_AND_REWIND, result || {});

                handle.close();

                // Mount the original-chat warning pill at the anchor
                // BEFORE the chat-switcher swaps the chat-history
                // innerHTML to the new fork. The current chat is still
                // the parent at this point, so anchorHost is live.
                if (anchorHost) {
                    const pillModule = await pillModulePromise;
                    if (pillModule && pillModule.ForkRewindWarningPill
                        && typeof pillModule.ForkRewindWarningPill.mount === 'function') {
                        try {
                            pillModule.ForkRewindWarningPill.mount(anchorHost, {
                                newChatName: (result && result.new_chat_name) || '',
                                timestamp: (result && result.timestamp_iso) || new Date().toISOString(),
                            });
                        } catch (_) {
                            // Pill mount is best-effort; soft no-op on
                            // detached anchor or module load failure.
                        }
                    }
                }

                // Auto-switch to the new fork + seed prompt input +
                // refresh the provenance pill (Slice 9 chain). The
                // override-text argument is the result.anchor_text the
                // backend extracted from the parent chat at fork time.
                await _openForkAndSeedPrompt(result);

                if (typeof window !== 'undefined' && typeof window.showToast === 'function') {
                    const name = (result && typeof result.new_chat_name === 'string')
                        ? result.new_chat_name
                        : 'new chat';
                    window.showToast('Forked to ' + name + '.', 'success');
                }

                resolve({ outcome: 'confirmed', result });
            }

            function _handleCancel() {
                handle.close();
                resolve({ outcome: 'cancelled' });
            }

            _fetchPreview();
        });
    }

    // Low-level execute escape for callers that drive the modal
    // externally (test stubs, future automation). Performs the same
    // POST + auto-switch chain previewForkAndRewind runs internally
    // without the modal surface; does NOT mount the warning pill (the
    // caller is responsible if they need it). confirmToken is forwarded
    // verbatim; callers obtain it from /revert/preview scope=
    // fork_and_rewind.
    async executeForkAndRewind(messageIndex, confirmToken) {
        const anchor = _resolveAnchorFromIndex(messageIndex);
        if (!anchor) {
            throw new Error('executeForkAndRewind: could not locate the selected message at index ' + messageIndex);
        }
        const { chatFile, sessionId } = _resolveSessionContext();
        // Endpoint URL local to the method body per the Phase C
        // territory marker; see previewForkAndRewind for the same
        // inline-constant rationale.
        // Phase C hotfix 2026-05-14: under /revert/ prefix for dispatcher match.
        const FORK_AND_REWIND_ENDPOINT = '/api/engine-rebuild/revert/fork-and-rewind';
        const result = await _post(FORK_AND_REWIND_ENDPOINT, {
            parent_chat_id: chatFile,
            anchor_message_id: anchor.messageId,
            session_id: sessionId,
            chat_file: chatFile,
            at_message_index: messageIndex,
            confirm_token: confirmToken,
        });
        await _openForkAndSeedPrompt(result);
        return result;
    }

    // -----------------------------------------------------------------------
    // Public API -- regenerate (Sprint 12.5 Slice 2F)
    // -----------------------------------------------------------------------
    //
    // Sprint 12.6 Slice 7 rewrite (BINDING per spec sections 4.2, 4.6, 4.7,
    // 8, 12.9 and Revert Parity Redux check-list Domains 1.2 / 2 / 9.2): the
    // Regenerate trigger now opens the shared MODE_ACTION confirmation modal
    // (action="Regenerate") instead of the legacy window.confirm dialog. The
    // backend route pair /api/engine-rebuild/revert/regenerate-{preview,execute}
    // composes revert_engine_redux.compute_revert_diff + execute_revert and
    // chat_history_truncator.truncate so the file rollback and the chat
    // truncation share one atomic cross-axis sequence under the server's
    // batch lock. Spec section 12.9 atomicity (no Cancel during execute) is
    // owned by the modal's executing state; this method only flips the state
    // and waits for the round-trip to settle.
    //
    // The fork_and_rewind compatibility path the Sprint 12.5 Slice 2F
    // implementation used is retired here -- it created a fork side effect
    // the spec section 4.2 modal explicitly excludes from Regenerate
    // (Regenerate stays in the same chat; only Fork / Fork+Rewind branch
    // a new chat). Above-anchor revert preservation per spec section 5.10.b
    // is unchanged in semantics because the redux execute path filters
    // EditLog records by the AI-message timestamp window (same predicate
    // _affected_files_for_session already enforces).
    //
    // Sub-step sequence (1 per visible behavior; mirrors the orchestrator
    // MD's Implementation Notes):
    //   1. DOM walk to locate the preceding user message; capture its
    //      chronological index + body text for the auto-resend that closes
    //      the action. Both reads happen BEFORE any modal mounts so a
    //      missing anchor surfaces a clean error toast rather than a
    //      mounted modal with no Confirm path.
    //   2. Mount the MODE_ACTION modal in pre-load state so the user sees
    //      the action title + declaration + skeleton file-list slot while
    //      the preview round-trip is in flight.
    //   3. POST /regenerate-preview with { session_id, chat_file,
    //      ai_message_index }. The response carries the pre-check record
    //      list, the aggregate counts, and the single-use confirm_token.
    //   4. Mount the Slice 6 RevertFileList into the modal's file-list
    //      slot via setFileListNode so the user previews what will revert.
    //      RevertFileList is loaded via a dynamic import() so the static
    //      import block at the top of this module stays untouched per the
    //      Phase C territory marker.
    //   5. On Confirm: flip the modal to executing state, POST
    //      /regenerate-execute with the captured token, refresh visible
    //      UI surfaces (history, file tree, staging bar), and dispatch
    //      streamController.sendMessageStreaming(originalUserText, ...)
    //      so the fresh AI response begins to stream. On Cancel: dismiss
    //      the modal; the server never received an execute call so the
    //      chat + workspace are untouched.
    //
    // The method returns a Promise that resolves with the same outcome
    // shape (`{ outcome: 'confirmed' | 'cancelled', ...}`) that the four
    // other RevertService action methods produce, so callers (the MRT
    // click handler chain in regenerate-message.js) can treat all five
    // actions uniformly.
    async regenerate(aiMessageIndex) {
        // ---- Step 1: anchor resolution (DOM-based reverse walk) ----------
        //
        // The DOM is the canonical chronological surface in the frontend:
        // .chat-message siblings under #chat-history mirror the persisted
        // chat array's user/assistant rows in order. Composite IDE-event
        // rows render WITHOUT .chat-message, so the sibling list already
        // excludes them by construction.
        const chatContainer = (typeof document !== 'undefined')
            ? document.getElementById('chat-history')
            : null;
        const allMsgEls = chatContainer
            ? Array.from(chatContainer.querySelectorAll('.chat-message'))
            : [];

        if (typeof aiMessageIndex !== 'number' || aiMessageIndex < 0 || aiMessageIndex >= allMsgEls.length) {
            throw new Error('regenerate: aiMessageIndex out of range');
        }

        let anchorEl = null;
        for (let i = aiMessageIndex - 1; i >= 0; i -= 1) {
            const el = allMsgEls[i];
            if (el && el.classList && el.classList.contains('user-msg')) {
                anchorEl = el;
                break;
            }
        }
        if (!anchorEl) {
            throw new Error('No preceding user message');
        }

        // Capture user message text from the DOM body. Held in a local
        // const so the Step 5 auto-resend reads the captured value rather
        // than a post-truncate chat-history lookup (truncation drops the
        // discarded suffix; the captured anchor text survives).
        const bodyEl = anchorEl.querySelector ? anchorEl.querySelector('.leading-relaxed') : null;
        const originalUserText = bodyEl
            ? ((bodyEl.innerText || bodyEl.textContent || '').trim())
            : '';
        if (!originalUserText) {
            throw new Error('regenerate: preceding user message has empty body');
        }

        // Sprint 12.7 HOTFIX-eta (BUG-3-prime parity): capture the persistent
        // msg.id from the AI turn so the backend can resolve the raw chat-file
        // index server-side, immune to display-layer filtering (ide_event and
        // fork_provenance rows hidden by history-poller.js render). Without
        // this, the DOM-walk index is sent and the server's truncation lands
        // at the wrong chat-file row -- deleting the preceding user message.
        //
        // Sprint 12.7 HOTFIX-iota: throw loudly if data-msg-id is empty.
        // history-poller.js + poll-history.js stamp non-empty ids (legacy_N
        // fallback when msg.id is missing); secondary emission sites also
        // stamp non-empty ids per the HOTFIX-iota audit. An empty id here
        // indicates either an emission path that wasn't audited or a future
        // render path that ships without an id. Surfacing the error converts
        // any silent regression vector into a user-visible failure (the user
        // can reload the page or fork to a fresh chat) rather than letting
        // the backend silently fall back to DOM-filtered index binding.
        const aiAnchorEl = allMsgEls[aiMessageIndex];
        const aiMessageId = (aiAnchorEl && aiAnchorEl.dataset && aiAnchorEl.dataset.msgId) || '';
        if (!aiMessageId) {
            throw new Error(
                'regenerate: AI message lacks data-msg-id; cannot safely resolve ' +
                'chat-file index. Reload the page or fork to a fresh chat. ' +
                '(If this happens repeatedly, the AI message render path is ' +
                'missing data-msg-id stamping.)'
            );
        }

        const { chatFile, sessionId } = _resolveSessionContext();
        // Endpoint URLs are local to the method body because the territory
        // marker scopes Slice 7 ownership to regenerate() only -- the
        // module-level endpoint constants (PREVIEW_ENDPOINT / EXECUTE_ENDPOINT
        // / FORK_ENDPOINT) sit in shared territory and stay untouched.
        const REGEN_PREVIEW_ENDPOINT = '/api/engine-rebuild/revert/regenerate-preview';
        const REGEN_EXECUTE_ENDPOINT = '/api/engine-rebuild/revert/regenerate-execute';

        // ---- Step 2-5: modal lifecycle wrapped in a Promise so the
        //                method resolves only when the user reaches a
        //                terminal outcome (confirmed OR cancelled).
        return new Promise((resolve, reject) => {
            const handle = openActionRevert({
                action: 'Regenerate',
                payload: null,
                onConfirm: () => _handleConfirm(),
                onCancel:  () => _handleCancel(),
                onRetry:   () => _fetchPreview(),
            });

            let currentToken = null;

            async function _fetchPreview() {
                try {
                    const data = await _post(REGEN_PREVIEW_ENDPOINT, {
                        session_id:       sessionId,
                        chat_file:        chatFile,
                        ai_message_index: aiMessageIndex,
                        ai_message_id:    aiMessageId || undefined,
                    });
                    currentToken = (data && data.confirm_token) || null;
                    if (!currentToken) {
                        handle.setError('Preview returned no confirmation token. Retry to refresh.');
                        return;
                    }
                    handle.setPayload(data);
                    _renderFileList(data && Array.isArray(data.records) ? data.records : []);
                } catch (err) {
                    const msg = (err && err.message) ||
                        'Regenerate preview failed. Check the connection and retry.';
                    handle.setError(msg);
                }
            }

            // Mount the Slice 6 file-list into the modal's file-list slot.
            // RevertFileList is loaded lazily via dynamic import() so the
            // static import block at the top of revert_service.js stays
            // untouched (Phase C territory marker). Failure to load the
            // module degrades to a plain-text count summary so the modal
            // still presents a usable confirmation pane.
            async function _renderFileList(records) {
                try {
                    const mod = await import('../components/file-list.js');
                    const FileListAPI = (mod && mod.RevertFileList)
                        || (typeof window !== 'undefined' && window.RevertFileList)
                        || null;
                    if (FileListAPI && typeof FileListAPI.render === 'function') {
                        const node = FileListAPI.render(records, { showFooter: true });
                        handle.setFileListNode(node);
                        if (typeof FileListAPI.attach === 'function') {
                            FileListAPI.attach(node);
                        }
                        return;
                    }
                    _renderFileListFallback(records);
                } catch (_) {
                    _renderFileListFallback(records);
                }
            }

            function _renderFileListFallback(records) {
                const wrap = document.createElement('div');
                wrap.className = 'rpm-file-list-fallback text-xs text-gray-300';
                wrap.setAttribute('data-testid', 'revert-preview-file-list-fallback');
                const count = Array.isArray(records) ? records.length : 0;
                wrap.textContent = count === 0
                    ? 'No file changes attributed to this assistant turn.'
                    : (count === 1
                        ? '1 file change attributed to this assistant turn.'
                        : count + ' file changes attributed to this assistant turn.');
                handle.setFileListNode(wrap);
            }

            async function _handleConfirm() {
                if (!currentToken) {
                    handle.setError('Confirmation token is missing. Retry to refresh.');
                    return;
                }
                handle.setExecuting();
                try {
                    const result = await _post(REGEN_EXECUTE_ENDPOINT, {
                        session_id:       sessionId,
                        chat_file:        chatFile,
                        ai_message_index: aiMessageIndex,
                        ai_message_id:    aiMessageId || undefined,
                        confirm_token:    currentToken,
                    });

                    // Refresh visible UI surfaces BEFORE the auto-resend
                    // begins streaming. Without this block the discarded
                    // assistant bubble would coexist with the new streaming
                    // bubble until the next polling tick, and the file-tree
                    // / staging bar would lag a turn behind the reverted
                    // disk state.
                    if (typeof window !== 'undefined') {
                        if (window.StagingManager && typeof window.StagingManager.reset === 'function') {
                            window.StagingManager.reset();
                        }
                        if (typeof document !== 'undefined') {
                            const chc = document.getElementById('chat-history');
                            if (chc) chc.innerHTML = '';
                        }
                        if (window.ScrollManager && typeof window.ScrollManager.showSkeleton === 'function') {
                            window.ScrollManager.showSkeleton();
                        }
                        if (typeof window.loadFileTree === 'function') {
                            window.loadFileTree();
                        }
                    }
                    resetLastHistoryFingerprint();
                    await pollHistory(true);

                    _emitCompletion('regenerate', result || {});

                    handle.close();

                    // Auto-resend: dispatch the captured anchor text via
                    // the same streamController surface every other revert
                    // action uses. skipUserPersist=true keeps the anchor
                    // user message intact in the post-truncate chat (the
                    // assistant turn is the only row that was dropped).
                    const streamCtl = (typeof window !== 'undefined' && window.streamController)
                        ? window.streamController
                        : null;
                    if (streamCtl && typeof streamCtl.sendMessageStreaming === 'function') {
                        await streamCtl.sendMessageStreaming(originalUserText, null, true);
                    } else if (typeof window !== 'undefined' && typeof window.sendMessageStreaming === 'function') {
                        await window.sendMessageStreaming(originalUserText, null, true);
                    } else {
                        const wireMsg = 'Regenerate completed rollback but auto-resend wiring is unavailable.';
                        if (typeof window !== 'undefined' && typeof window.showToast === 'function') {
                            window.showToast(wireMsg, 'error');
                        }
                        reject(new Error(wireMsg));
                        return;
                    }

                    resolve({ outcome: 'confirmed', result });
                } catch (err) {
                    if (err && err.status === 409 && err.code === 'stale_confirm_token') {
                        // Single defensive retry: refresh the preview so
                        // the user can confirm with a fresh token.
                        await _fetchPreview();
                        return;
                    }
                    const msg = (err && err.message) ||
                        'Regenerate failed during execution.';
                    handle.setError(msg);
                    if (typeof window !== 'undefined' && typeof window.showToast === 'function') {
                        window.showToast('Regenerate failed: ' + msg, 'error');
                    }
                }
            }

            function _handleCancel() {
                handle.close();
                resolve({ outcome: 'cancelled' });
            }

            // Kick off the preview round-trip immediately so the modal
            // populates without a user-visible blank pre-load pause.
            _fetchPreview();
        });
    }

    // -----------------------------------------------------------------------
    // Private orchestrator
    // -----------------------------------------------------------------------

    // Shared orchestration path for all four scopes:
    //   1. Construct modal in loading state; mount to document.body; show.
    //   2. POST /preview -- on success: modal.setReady(payload).
    //      On failure: modal.setError(message); user can Retry.
    //   3. When user clicks Confirm: modal.setConfirming(); POST /execute.
    //      On 200: dispatch completion event; modal.hide(); modal.destroy().
    //      On 409 stale_confirm_token: re-fetch preview; set modal back to
    //      ready with fresh payload + new token so user re-confirms.
    //      On other error: modal.setError(message); retry path stays open.
    //   4. When user clicks Cancel: modal.hide(); modal.destroy(). No
    //      side effects.
    //   5. When user clicks Retry (from error state): repeat step 2.
    //
    // scope  -- one of the SCOPE_* constants.
    // params -- object with the scope-specific fields (card_op_id OR
    //           at_message_index, plus chat_file + session_id).
    //
    // Returns a Promise that resolves to { outcome: 'confirmed' | 'cancelled',
    // result? } where result is the raw RevertExecuteResponse on confirmation.
    _previewAndExecute(scope, params) {
        return new Promise((resolve) => {
            const variant = SCOPE_TO_VARIANT[scope];

            // Store the current token so the confirm handler can use the
            // most recently-fetched token even after a stale-token re-preview.
            let currentToken = null;

            // Build the modal. Start in loading state -- the preview fetch
            // will populate it.
            const modal = new RevertPreviewModal({
                variant,
                payload: null,
                state:   'loading',
                onConfirm: () => _handleConfirm(),
                onCancel:  () => _handleCancel(),
                onRetry:   () => _fetchPreview(),
            });

            modal.mount(document.body);
            modal.show();

            // -- Preview fetch -----------------------------------------------

            async function _fetchPreview() {
                modal.setLoading();
                try {
                    const data = await _post(PREVIEW_ENDPOINT, { scope, ...params });
                    currentToken = data.confirm_token || null;
                    // Forward the preview payload directly to the modal. The
                    // modal selects which payload fields to render based on
                    // the variant it was constructed with.
                    modal.setReady(data);
                } catch (err) {
                    const msg = (err && err.message) ||
                        'Preview failed. Check your connection and try again.';
                    modal.setError(msg);
                }
            }

            // -- Confirm handler ---------------------------------------------

            async function _handleConfirm() {
                // SB-3 fix (Option A): acquire a fresh confirm_token immediately
                // on confirm click, then submit execute without delay. This closes
                // the staleness window: any TTL expiry or background preview call
                // that issued a new token between the initial fetch and this confirm
                // click is irrelevant because we never rely on the stored token at
                // execution time.
                modal.setConfirming();

                let freshToken = null;
                try {
                    const freshData = await _post(PREVIEW_ENDPOINT, { scope, ...params });
                    freshToken = freshData.confirm_token || null;
                } catch (err) {
                    const msg = (err && err.message) ||
                        'Preview failed. Check your connection and try again.';
                    modal.setError(msg);
                    return;
                }

                if (!freshToken) {
                    modal.setError('Session token missing. Please retry the preview.');
                    return;
                }

                // Sync the closure token so that a subsequent Retry-from-error
                // path (via _fetchPreview) also benefits from the updated baseline.
                currentToken = freshToken;

                try {
                    const executeBody = { scope, ...params, confirm_token: currentToken };
                    const result = await _post(EXECUTE_ENDPOINT, executeBody);
                    // Success path: emit completion, close modal, resolve.
                    _emitCompletion(scope, result);
                    modal.hide();
                    modal.destroy();
                    // Spec s4.5: after Variant 1 (fork) and Variant 3 (fork_and_rewind)
                    // confirm, the prompt input gains focus so the user can type a fresh
                    // message from the fork point. Variant 2 (rewind) and Variant 4 (card)
                    // preserve chat; no focus move needed. The edit-pencil Variant 1 path
                    // calls previewFork() without a distinguishing signal (Territory Guard
                    // prevents modifying message-edit-pencil.js); the pencil's own cancelEdit()
                    // teardown re-focuses its _trigger and the host message leaves the DOM on
                    // re-render, masking this transient prompt-input focus.
                    if (scope === SCOPE_FORK || scope === SCOPE_FORK_AND_REWIND) {
                        document.getElementById('prompt-input')?.focus();
                    }
                    resolve({ outcome: 'confirmed', result });
                } catch (err) {
                    if (err && err.status === 409 && err.code === 'stale_confirm_token') {
                        // Defense-in-depth: the pre-confirm refresh should make this
                        // branch unreachable under normal conditions. If it fires, cycle
                        // back to ready so the user can confirm once more.
                        await _fetchPreview();
                    } else {
                        // Other server or network error. Show error state so the user
                        // can Retry (which re-fetches preview) or Cancel.
                        const msg = (err && err.message) ||
                            'Action failed. The server could not complete the revert.';
                        modal.setError(msg);
                    }
                }
            }

            // -- Cancel handler ----------------------------------------------

            function _handleCancel() {
                modal.hide();
                modal.destroy();
                resolve({ outcome: 'cancelled' });
            }

            // Kick off the initial preview fetch immediately.
            _fetchPreview();
        });
    }
}

// Singleton export -- matches the project convention (engine_dispatcher.js,
// agent_service.js, rebuild_stream_client.js all export a single instance).
export const revertService = new RevertService();

// Browser-global shim for non-module script contexts (index.html includes
// that have not yet migrated to ES-module imports). Removed when the
// rebuild-engine module migration is complete.
// TODO(rebuild-engine module migration): remove window assignment once all
// consumers import revertService via ES module specifier.
if (typeof window !== 'undefined') {
    window.revertService = revertService;
    // Settings role-delete path also needs the role-reset modal; expose it
    // so roles-editor.js can show the same UI on settings-side deletions
    // (delete role -> agents using it get reset to default -> notify user).
    window.showRoleResetModal = _showRoleResetModal;
}
