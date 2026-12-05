// js/utils/ui-utilities.js
// T6.8e: UI utilities — Toast, Copy, Context Wheel, Project Switch, Cleanup, Chat Resize
// Extracted from index.html inline script

// ================================================================
// Toast Notification System
// ================================================================
function showToast(message, type = 'info') {
    const colors = {
        success: 'bg-green-600',
        error: 'bg-red-600',
        info: 'bg-blue-600',
        warning: 'bg-yellow-600'
    };
    const icons = {
        success: 'ri-check-line',
        error: 'ri-close-line',
        info: 'ri-information-line',
        warning: 'ri-alert-line'
    };

    const toast = document.createElement('div');
    // hr-toast: the phone layout moves it above its bottom bar (phone-shell.css).
    toast.className = `hr-toast fixed bottom-6 right-6 ${colors[type]} text-white px-4 py-3 rounded-lg shadow-lg flex items-center space-x-2 z-50 transform transition-all duration-300 translate-y-4 opacity-0`;
    toast.innerHTML = `<i class="${icons[type]}"></i><span>${message}</span>`;
    document.body.appendChild(toast);

    // Animate in
    requestAnimationFrame(() => {
        toast.classList.remove('translate-y-4', 'opacity-0');
    });

    // Remove after 3s
    setTimeout(() => {
        toast.classList.add('translate-y-4', 'opacity-0');
        setTimeout(() => toast.remove(), 300);
    }, 3000);
}
window.showToast = showToast;

// A notice the person must be able to READ (modelsense-floor attempt 3): a
// plain sentence from the server about what was sent, e.g. that a model took
// no reasoning level. Unlike a toast it stays NOTICE_MS (12 s) or until its
// close button is pressed, and it is built with textContent only -- the text
// never reaches innerHTML. Attempt 4: notices never cover each other -- they
// stack in one lane (#hr-notice-stack, js/styles/model-notice.css), the
// newest below the last, at most NOTICE_MAX at once (the oldest makes room).
// The lane takes no taps; only each notice's own box does.
const NOTICE_MS = 12000;
const NOTICE_MAX = 3;
function noticeStack() {
    let stack = document.getElementById('hr-notice-stack');
    if (!stack) {
        stack = document.createElement('div');
        stack.id = 'hr-notice-stack';
        stack.setAttribute('aria-live', 'polite');
        document.body.appendChild(stack);
    }
    return stack;
}
function showNotice(text) {
    if (!text) return null;
    const stack = noticeStack();
    const note = document.createElement('div');
    note.className = 'hr-notice';
    note.setAttribute('role', 'status');
    note.setAttribute('data-model-notice', '1');
    const body = document.createElement('span');
    body.className = 'hr-notice-text';
    body.textContent = String(text);
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'hr-notice-close';
    close.setAttribute('aria-label', 'Dismiss this notice');
    close.setAttribute('data-model-notice-dismiss', '1');
    close.textContent = '\u00d7';
    note.appendChild(body);
    note.appendChild(close);
    let gone = false;
    const remove = (now) => {
        if (gone) return;
        gone = true;
        note.removeAttribute('data-model-notice');   // no longer counted as shown
        note.classList.remove('hr-notice-in');
        if (now === true) note.remove();
        else setTimeout(() => note.remove(), 300);
    };
    note.__hrRemove = remove;
    // a burst never piles past NOTICE_MAX: the oldest shown notice makes room
    const shown = stack.querySelectorAll('[data-model-notice]');
    for (let i = 0; i <= shown.length - NOTICE_MAX; i++) {
        if (typeof shown[i].__hrRemove === 'function') shown[i].__hrRemove(true);
        else shown[i].remove();
    }
    stack.appendChild(note);
    requestAnimationFrame(() => { if (!gone) note.classList.add('hr-notice-in'); });
    close.addEventListener('click', remove);
    setTimeout(remove, NOTICE_MS);
    return note;
}
window.showNotice = showNotice;

// ================================================================
// Copy Message to Clipboard
// ================================================================
function copyMessage(messageId) {
    const msgEl = document.querySelector(`[data-msg-id="${messageId}"]`);
    if (!msgEl) return;

    // Extract text from the message body (skip the header row with sender name / actions)
    const bodyEl = msgEl.querySelector('.leading-relaxed') || msgEl.querySelector('.stream-content');
    if (!bodyEl) return;

    const text = bodyEl.innerText || bodyEl.textContent || '';
    if (!text.trim()) return;

    navigator.clipboard.writeText(text.trim()).then(() => {
        showToast('Copied to clipboard', 'success');
    }).catch(() => {
        // Fallback for older browsers / insecure contexts
        const ta = document.createElement('textarea');
        ta.value = text.trim();
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand('copy'); showToast('Copied to clipboard', 'success'); }
        catch (e) { showToast('Failed to copy', 'error'); }
        document.body.removeChild(ta);
    });
}
window.copyMessage = copyMessage;

// ================================================================
// Context Wheel Initialization
// ================================================================
(function initContextWheelModule() {
    let _lastWheelRefresh = 0;
    let _wheelRefreshTimer = null;

    /**
     * Initialize Context Wheel component for token usage visualization.
     * Called on page load and after chat switches.
     */
    function initContextWheel() {
        const container = document.getElementById('context-wheel-container');
        if (container && typeof ContextWheel !== 'undefined' && !window.contextWheel) {
            window.contextWheel = new ContextWheel(container);
            console.log('📊 [Context Wheel] Initialized');
            // Initial refresh with current chat
            refreshContextWheel();
        }
    }
    window.initContextWheel = initContextWheel;

    /**
     * Refresh Context Wheel with current chat stats.
     * T1.2: Trailing-edge debounce (5s cooldown). If a call arrives during
     * cooldown, it is DEFERRED (not dropped) — guaranteed to fire after cooldown.
     * force=true bypasses the cooldown entirely (manual refresh, init, chat switch).
     */
    function refreshContextWheel(force) {
        if (!window.contextWheel || !window.currentChat) return;
        const now = Date.now();
        const targetSelector = document.getElementById('target-selector');
        const model = targetSelector?.value || 'claude-haiku-4-5-20251001';

        if (force) {
            clearTimeout(_wheelRefreshTimer);
            _wheelRefreshTimer = null;
            _lastWheelRefresh = now;
            window.contextWheel.refresh(window.currentChat, model);
            return;
        }

        const elapsed = now - _lastWheelRefresh;
        if (elapsed >= 5000) {
            clearTimeout(_wheelRefreshTimer);
            _wheelRefreshTimer = null;
            _lastWheelRefresh = now;
            window.contextWheel.refresh(window.currentChat, model);
        } else if (!_wheelRefreshTimer) {
            _wheelRefreshTimer = setTimeout(() => {
                _wheelRefreshTimer = null;
                _lastWheelRefresh = Date.now();
                if (window.contextWheel && window.currentChat) {
                    const m = targetSelector?.value || 'claude-haiku-4-5-20251001';
                    window.contextWheel.refresh(window.currentChat, m);
                }
            }, 5000 - elapsed);
        }
    }
    window.refreshContextWheel = refreshContextWheel;

    // Auto-initialize when DOM is ready
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initContextWheel);
    } else {
        setTimeout(initContextWheel, 100); // Slight delay to ensure ContextWheel class is loaded
    }
})();

// ================================================================
// Project Switcher (Phase 14)
// ================================================================
// At the PC the server opens the Windows folder dialog; from any other device
// (or a PC with no tkinter) it answers "use-sheet" and the folder sheet opens
// here instead (js/components/folder-sheet.js, phonefolder). Every opener
// button is disabled while its request is in flight, so two taps send one.
var _switchInFlight = false;
function _projectOpeners() {
    return Array.prototype.slice.call(document.querySelectorAll('#project-btn, .open-folder-btn'));
}
async function switchProject() {
    if (_switchInFlight) return;
    _switchInFlight = true;
    const openers = _projectOpeners();
    openers.forEach(function (b) { b.disabled = true; });
    const btn = document.querySelector('#project-btn i');
    if (btn) btn.classList.add('fa-spin');

    try {
        const response = await fetch('/api/project/switch', { method: 'POST' });
        const data = await response.json();

        if (data.status === 'success') {
            // unsaved editor text is kept in this tab first (js/components/stale-page-bar.js);
            // when it can't be, the bar asks before the reload instead of losing it
            const kept = typeof window.hrKeepUnsaved === 'function' ? await window.hrKeepUnsaved() : { ok: true };
            if (!kept.ok && typeof window.hrShowProjectChanged === 'function') {
                window.hrShowProjectChanged('The project folder was switched. Reload to open it.');
            } else {
                setTimeout(function () { window.location.reload(); }, 500);
            }
        } else if (data.status === 'use-sheet' && window.FolderSheet) {
            window.FolderSheet.open();
        } else if (data.status === 'cancelled') {
            console.log('[Workspace] Project switch cancelled by user');
        } else {
            if (typeof showToast === 'function') {
                showToast('Failed to switch project: ' + (data.message || 'Unknown error'), 'error');
            }
        }
    } catch (e) {
        console.error('[Workspace] Project switch error:', e);
        if (typeof showToast === 'function') {
            showToast('Failed to switch project: ' + e.message, 'error');
        }
    } finally {
        if (btn) btn.classList.remove('fa-spin');
        openers.forEach(function (b) { b.disabled = false; });
        _switchInFlight = false;
    }
}
window.switchProject = switchProject;

// ================================================================
// Every file write from the page (/api/files/*) is stamped with the project
// it was opened under (phonefolder)
// ================================================================
// The root this page was opened under is read at load. Every file write
// (hrProjectFetch) carries it as X-HR-Project-Root; when another device has
// switched the project since, the server answers 409 "project-changed" and the
// page says so (js/components/stale-page-bar.js, which keeps unsaved text
// over the reload) instead of writing the file into the new project. Other
// page requests (ui-state, chat) are not stamped.
// When the read at load fails (the server restarting), the first write that
// finds no root reads it again, so the stamp is never silently off for the
// page's whole life (fix round 4).
function _hrReadPageRoot() {
    return fetch('/api/files/root', { cache: 'no-store' })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) { return d && typeof d.root === 'string' ? d.root : null; })
        .catch(function () { return null; });       // null: the read failed, '' : no project
}
var _hrPageRootRead = _hrReadPageRoot();
window.hrPageRoot = _hrPageRootRead.then(function (r) { return r || ''; });

async function _hrStampRoot() {
    var pending = _hrPageRootRead;
    var root = await pending;
    if (root === null) {
        if (_hrPageRootRead === pending) {          // one re-read for writes racing here
            _hrPageRootRead = _hrReadPageRoot();
            window.hrPageRoot = _hrPageRootRead.then(function (r) { return r || ''; });
        }
        root = await _hrPageRootRead;
    }
    return root || '';
}

async function hrProjectFetch(url, opts) {
    var init = Object.assign({}, opts || {});
    var root = await _hrStampRoot();
    var headers = new Headers(init.headers || {});
    if (root) headers.set('X-HR-Project-Root', encodeURIComponent(root));
    init.headers = headers;
    var response = await fetch(url, init);
    if (response.status === 409) {
        response.clone().json().then(function (body) {
            if (body && body.code === 'project-changed' && window.hrShowProjectChanged) {
                window.hrShowProjectChanged(body.message);     // js/components/stale-page-bar.js
            }
        }).catch(function () { /* not JSON: an ordinary 409 */ });
    }
    return response;
}

window.hrProjectFetch = hrProjectFetch;

// ================================================================
// Storage & Cleanup Utility
// ================================================================
async function scanForCleanup() {
    const btn = event.target;
    btn.innerHTML = '<i class="fa fa-circle-notch fa-spin"></i> Scanning...';
    btn.disabled = true;

    try {
        const res = await fetch('/api/cleanup/scan');
        const data = await res.json();
        const stats = document.getElementById('cleanup-stats');
        const execBtn = document.getElementById('btn-exec-cleanup');

        const orphanedCount = data.checkpoints.orphaned || 0;
        const orphanedSize = (data.checkpoints.storage_bytes / 1024).toFixed(2);

        stats.innerHTML = `Found <b>${orphanedCount}</b> orphaned checkpoint(s) taking up ${orphanedSize} KB.`;
        stats.classList.remove('hidden');

        if (orphanedCount > 0) {
            execBtn.classList.remove('hidden');
        } else {
            execBtn.classList.add('hidden');
            stats.innerHTML = '<span class="text-green-400"><i class="fa fa-check-circle"></i> System is clean!</span>';
        }

        // S7b: old-revert-backup (.fork-backup sidecar) dimension
        const sc = data.sidecars || { count: 0, storage_bytes: 0 };
        const scStats = document.getElementById('sidecar-stats');
        const scBtn = document.getElementById('btn-exec-sidecar-cleanup');
        if (scStats && scBtn) {
            if (sc.count > 0) {
                const scKB = (sc.storage_bytes / 1024).toFixed(2);
                scStats.innerHTML = `Found <b>${sc.count}</b> old revert backup(s) (${scKB} KB) beyond the keep-window. These are copies of messages you previously reverted away; there is no in-app restore for them today.`;
                scStats.classList.remove('hidden');
                scBtn.classList.remove('hidden');
                scBtn.dataset.staleCount = String(sc.count);
            } else {
                scStats.classList.add('hidden');
                scBtn.classList.add('hidden');
            }
        }
    } catch (e) {
        showToast("Scan failed: " + e.message, "error");
    } finally {
        btn.innerHTML = '<i class="fa fa-search"></i> Scan for Orphans';
        btn.disabled = false;
    }
}
window.scanForCleanup = scanForCleanup;

async function executeCleanup() {
    // Read the clicked button before the dialog: window.event is gone after an await.
    const btn = event.target;
    if (!(await window.SettingsDialog.confirm({
        danger: true,
        title: 'Delete the orphaned checkpoints?',
        consequence: 'Checkpoints that no chat uses any more are removed from disk and cannot be restored.',
        confirmLabel: 'Delete checkpoints',
        cancelLabel: 'Keep them'
    }))) return;

    btn.innerHTML = '<i class="fa fa-circle-notch fa-spin"></i> Cleaning...';
    btn.disabled = true;

    try {
        const res = await fetch('/api/cleanup/execute', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ checkpoints: true })
        });
        const data = await res.json();

        showToast(`🧹 Cleanup Complete: Removed ${data.checkpoints_removed} checkpoint(s)`, "success");
        document.getElementById('cleanup-stats').innerHTML = '<span class="text-green-400"><i class="fa fa-check-circle"></i> System is clean!</span>';
        btn.classList.add('hidden');
    } catch (e) {
        showToast("Cleanup failed: " + e.message, "error");
        btn.disabled = false;
    }
}
window.executeCleanup = executeCleanup;

async function executeSidecarCleanup() {
    // Resolve the button by id (not event.target) so clicking the inner <i> icon
    // still yields the real staleCount in the confirm + the correct spinner target.
    const btn = document.getElementById('btn-exec-sidecar-cleanup');
    const n = btn.dataset.staleCount || '0';
    if (!(await window.SettingsDialog.confirm({
        danger: true,
        title: `Delete ${n} old revert backup(s)?`,
        message: 'Each is a copy of messages you reverted away earlier. Your current chats and files are not affected.',
        consequence: 'Those old messages can no longer be recovered, not even by hand from disk.',
        confirmLabel: 'Delete backups',
        cancelLabel: 'Keep them'
    }))) return;

    btn.innerHTML = '<i class="fa fa-circle-notch fa-spin"></i> Cleaning...';
    btn.disabled = true;
    try {
        const res = await fetch('/api/cleanup/execute', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ sidecars: true })
        });
        const data = await res.json();
        showToast(`🧹 Removed ${data.sidecars_removed} old revert backup(s)`, "success");
        document.getElementById('sidecar-stats').innerHTML =
            '<span class="text-green-400"><i class="fa fa-check-circle"></i> Revert backups are within the retention window.</span>';
        btn.classList.add('hidden');
    } catch (e) {
        showToast("Sidecar cleanup failed: " + e.message, "error");
        btn.disabled = false;
    }
}
window.executeSidecarCleanup = executeSidecarCleanup;

// ================================================================
// Chat Pane Resize Controller
// ================================================================
(function initChatResize() {
    const STORAGE_KEY = 'hyperrelay_chat_pane_width';
    const MIN_WIDTH = 320;
    const MAX_WIDTH = 900;
    const DEFAULT_WIDTH = 480;

    const pane = document.getElementById('chat-pane');
    const handle = document.getElementById('chat-resize-handle');
    if (!pane || !handle) return;

    // Restore persisted width
    const saved = parseInt(localStorage.getItem(STORAGE_KEY), 10);
    if (saved && saved >= MIN_WIDTH && saved <= MAX_WIDTH) {
        pane.style.width = saved + 'px';
    }

    let isDragging = false;
    let startX = 0;
    let startWidth = 0;

    handle.addEventListener('mousedown', function (e) {
        e.preventDefault();
        isDragging = true;
        startX = e.clientX;
        startWidth = pane.offsetWidth;
        handle.dataset.dragging = '1';
        handle.style.background = 'rgba(59,130,246,0.5)';
        document.body.style.cursor = 'col-resize';
        document.body.style.userSelect = 'none';
    });

    document.addEventListener('mousemove', function (e) {
        if (!isDragging) return;
        // Chat pane is on the right, so dragging left = wider
        const delta = startX - e.clientX;
        const newWidth = Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, startWidth + delta));
        pane.style.width = newWidth + 'px';
    });

    document.addEventListener('mouseup', function () {
        if (!isDragging) return;
        isDragging = false;
        delete handle.dataset.dragging;
        handle.style.background = 'transparent';
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
        // Persist width
        localStorage.setItem(STORAGE_KEY, pane.offsetWidth);
        // Trigger Monaco resize if editor exists
        if (window.monacoEditor && typeof window.monacoEditor.layout === 'function') {
            window.monacoEditor.layout();
        }
    });
})();
