// js/components/revert-modal-consumer.js
// Sprint 12.7 C7 -- M1 consumer for revert confirmation flows.
// Spec: docs/superpowers/specs/2026-05-25-c7-revert-flow-rewrite-design.md

'use strict';

import {
    ACTION_CONFIGS,
    buildCardRow,
    buildActionPayload,
    buildActionPrimaryButton,
    buildActionPreloadButton,
    buildErrorState,
    buildCancelButton,
    buildRetryButton,
} from './revert-preview-payloads.js';

// --- Action-mode state constants ---
const STATE_PRELOAD = 'pre-load';
const STATE_READY = 'ready';
const STATE_EXECUTING = 'executing';
const STATE_ERROR = 'error';

/**
 * Open the revert confirmation modal for action-mode flows.
 * Returns a handle for driving state transitions from the service.
 *
 * @param {object} opts
 * @param {string} opts.action - 'OG Revert' | 'Fork' | 'Fork+Rewind' | 'Regenerate'
 * @param {object|null} opts.payload - initial payload (null = start in preload)
 * @param {function} opts.onConfirm - called on primary click
 * @param {function} opts.onCancel - called on any cancel path
 * @param {function} [opts.onRetry] - called on Retry click in error state
 * @returns {{ setPayload, setError, setExecuting, setFileListNode, close }}
 */
export function openActionRevert({ action, payload, onConfirm, onCancel, onRetry }) {
    const config = ACTION_CONFIGS[action];
    if (!config) {
        throw new Error('openActionRevert: unknown action "' + action + '"');
    }

    let state = (payload != null) ? STATE_READY : STATE_PRELOAD;
    let busy = false;
    let bodyContainer = document.createElement('div');
    let footerContainer = document.createElement('div');
    let fileListNode = null;
    let currentPayload = payload || {};

    // Build initial body + footer
    _renderBody();
    _renderFooter();

    // Open M1 shell (consumer-managed dismissal per spec SS4.4)
    window.modalShell.open({
        title: config.title,
        eyebrow: config.destructive ? 'destructive · cannot be undone' : '',
        body: bodyContainer,
        footer: footerContainer,
        shortcut: 'Esc cancel · ↵ confirm',
        closeOnEsc: false,
        closeOnScrim: false,
    });

    // Consumer-managed listeners (spec SS4.4)
    const scrimEl = document.querySelector('.modal-scrim[data-close]');
    document.addEventListener('keydown', _onKeydown, true);
    if (scrimEl) scrimEl.addEventListener('click', _onScrimClick);

    // --- Handle returned to caller ---
    return { setPayload: _setPayload, setError: _setError, setExecuting: _setExecuting, setFileListNode: _setFileListNode, close: _close };

    // --- State transition methods ---
    function _setPayload(data) {
        currentPayload = data || {};
        state = STATE_READY;
        busy = false;
        window.modalShell.setBusy(false);
        _renderBody();
        _renderFooter();
    }

    function _setError(msg) {
        state = STATE_ERROR;
        busy = false;
        window.modalShell.setBusy(false);
        _clearNode(bodyContainer);
        bodyContainer.appendChild(buildErrorState(msg || 'An error occurred.'));
        bodyContainer.classList.remove('modal-body-busy');
        _renderFooter();
    }

    function _setExecuting() {
        state = STATE_EXECUTING;
        busy = true;
        window.modalShell.setBusy(true);
        bodyContainer.classList.add('modal-body-busy');
        _renderFooter();
    }

    function _setFileListNode(node) {
        fileListNode = node || null;
        const slot = bodyContainer.querySelector('[data-testid="revert-preview-file-list-slot"]');
        if (slot && fileListNode) {
            _clearNode(slot);
            slot.appendChild(fileListNode);
        }
    }

    function _close() {
        _cleanup();
        window.modalShell.close();
    }

    // --- Internal rendering ---
    function _renderBody() {
        _clearNode(bodyContainer);
        if (state === STATE_PRELOAD) {
            const skel = document.createElement('div');
            skel.className = 'flex flex-col gap-2 py-4';
            for (let i = 0; i < 3; i++) {
                const bar = document.createElement('div');
                bar.className = 'h-3 rounded bg-zinc-800 animate-pulse';
                bar.style.width = (70 + i * 10) + '%';
                skel.appendChild(bar);
            }
            bodyContainer.appendChild(skel);
        } else {
            const body = buildActionPayload(config, currentPayload);
            bodyContainer.appendChild(body);
            if (fileListNode) {
                const slot = bodyContainer.querySelector('[data-testid="revert-preview-file-list-slot"]');
                if (slot) {
                    _clearNode(slot);
                    slot.appendChild(fileListNode);
                }
            }
        }
        bodyContainer.classList.remove('modal-body-busy');
    }

    function _renderFooter() {
        _clearNode(footerContainer);
        footerContainer.className = 'flex justify-end gap-2';

        if (state === STATE_EXECUTING) {
            footerContainer.appendChild(_buildExecutingFooter(config.executingLabel));
            return;
        }
        if (state === STATE_ERROR) {
            const cancel = buildCancelButton();
            cancel.addEventListener('click', _doCancel);
            footerContainer.appendChild(cancel);
            const retry = buildRetryButton();
            retry.addEventListener('click', function () {
                if (typeof onRetry === 'function') onRetry();
            });
            footerContainer.appendChild(retry);
            return;
        }
        // preload + ready
        const cancel = buildCancelButton();
        cancel.addEventListener('click', _doCancel);
        footerContainer.appendChild(cancel);
        const primary = (state === STATE_PRELOAD)
            ? buildActionPreloadButton(config)
            : buildActionPrimaryButton(config);
        if (state === STATE_READY) {
            primary.addEventListener('click', function () {
                if (typeof onConfirm === 'function') onConfirm();
            });
        }
        footerContainer.appendChild(primary);
    }

    // --- Dismissal handlers (spec SS4.4) ---
    function _onKeydown(e) {
        if (e.key === 'Escape') {
            if (busy) return;
            e.preventDefault();
            e.stopPropagation();
            _doCancel();
        }
    }

    function _onScrimClick(e) {
        if (busy) return;
        e.preventDefault();
        _doCancel();
    }

    function _doCancel() {
        _cleanup();
        window.modalShell.close();
        if (typeof onCancel === 'function') onCancel();
    }

    function _cleanup() {
        document.removeEventListener('keydown', _onKeydown, true);
        if (scrimEl) scrimEl.removeEventListener('click', _onScrimClick);
    }

    // --- Utilities ---
    function _buildExecutingFooter(label) {
        const wrap = document.createElement('div');
        wrap.className = 'flex items-center gap-2 text-xs text-zinc-400';
        const spinner = document.createElement('i');
        spinner.className = 'fa-solid fa-spinner fa-spin';
        spinner.setAttribute('aria-hidden', 'true');
        wrap.appendChild(spinner);
        const text = document.createElement('span');
        text.textContent = label || 'Executing...';
        wrap.appendChild(text);
        return wrap;
    }

    function _clearNode(node) {
        while (node.firstChild) node.removeChild(node.firstChild);
    }
}

// Window registration for non-module consumers (mirrors the convention
// used by revert-preview-modal.js and modal-shell.js). Enables
// fdcResolveConsumer in file-diff-card-revert-state.js to locate the
// consumer at runtime without a static import (required for the
// vm.runInThisContext test harness in test_file_diff_card.js).
if (typeof window !== 'undefined') {
    window.openCardRevert = openCardRevert;
}

/**
 * Open the revert confirmation modal for per-card flows.
 * Simplified path: ready -> close (no preload or executing).
 *
 * @param {object} opts
 * @param {object} opts.payload - { path, action, diff_stats }
 * @param {HTMLElement} [opts.trigger] - focus restore target
 * @param {function} opts.onConfirm
 * @param {function} opts.onCancel
 */
export function openCardRevert({ payload, trigger, onConfirm, onCancel }) {
    const bodyContainer = document.createElement('div');
    bodyContainer.appendChild(buildCardRow(payload || {}));

    const footerContainer = document.createElement('div');
    footerContainer.className = 'flex justify-end gap-2';
    const cancel = buildCancelButton();
    cancel.addEventListener('click', _doCancel);
    footerContainer.appendChild(cancel);

    const confirm = document.createElement('button');
    confirm.className = 'btn btn-sm btn-destructive';
    confirm.textContent = 'Revert';
    confirm.addEventListener('click', function () {
        _cleanup();
        window.modalShell.close();
        if (typeof onConfirm === 'function') onConfirm();
    });
    footerContainer.appendChild(confirm);

    window.modalShell.open({
        title: 'Confirm Revert',
        eyebrow: 'destructive · cannot be undone',
        body: bodyContainer,
        footer: footerContainer,
        shortcut: 'Esc cancel · ↵ confirm',
        closeOnEsc: false,
        closeOnScrim: false,
    });

    const scrimEl = document.querySelector('.modal-scrim[data-close]');
    document.addEventListener('keydown', _onKeydown, true);
    if (scrimEl) scrimEl.addEventListener('click', _onScrimClick);

    function _onKeydown(e) {
        if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            _doCancel();
        }
    }
    function _onScrimClick(e) {
        e.preventDefault();
        _doCancel();
    }
    function _doCancel() {
        _cleanup();
        window.modalShell.close();
        if (typeof onCancel === 'function') onCancel();
    }
    function _cleanup() {
        document.removeEventListener('keydown', _onKeydown, true);
        if (scrimEl) scrimEl.removeEventListener('click', _onScrimClick);
    }
}
