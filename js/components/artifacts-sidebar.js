// ================================================================
// Artifacts Sidebar -- Sprint 12.7 Pre-K4 Item 3 flex-member refactor
// ----------------------------------------------------------------
// State model (per-chat):
//   localStorage['hr.artifactsPanelOpen.<chatId>'] -- per-chat panel open
//                                                      state (survives reload;
//                                                      switching to a chat
//                                                      applies that chat's state)
//   localStorage['hr.artifactsPanelWidth']         -- global splitter-set
//                                                      width (320-720px;
//                                                      shared across chats)
//   _visible                                        -- in-memory render state
//
// Layout: refactored from Tailwind 'fixed top-0 right-0' overlay to a flex
// member sibling of .chat-content inside .chat-and-artifact-wrapper.
// Inner markup (#artifacts-content, #artifacts-count, #artifacts-path,
// refresh/close buttons) preserved verbatim; refreshArtifacts() data-fetch
// contract unchanged.
//
// LA revisions 2026-05-22:
//   (1) "we want it to open, just push the chat to the side to make room"
//       -- removed the prior viewport-narrow refusal-to-open + auto-close.
//   (2) "must survive refreshes" + "switching to chats that had the window
//       open it must remain at that state" -- per-chat panel state. Each
//       chat remembers whether its panel was open at last user toggle;
//       switching to a chat applies that chat's persisted state. The
//       chat-switch hook no longer closes the panel; chat-list.js calls
//       applyArtifactPanelForCurrentChat() after updating currentChat.
// ================================================================

const LS_OPEN_PREFIX = 'hr.artifactsPanelOpen.';
const LS_WIDTH = 'hr.artifactsPanelWidth';
const PANEL_MIN_WIDTH = 320;      // px; clamp floor (panel usability minimum)
const PANEL_MAX_WIDTH = 720;      // px; clamp ceiling
const SPLITTER_KEYBOARD_NUDGE = 16; // px; arrow-key resize step (a11y)
const RESIZE_DEBOUNCE_MS = 100;

let _visible = false;
let _resizeDebounceTimer = null;

// Single-slot mutual exclusion: the right-side area holds exactly one
// panel. Future panels query window.__activeRightSidePanel before opening.
window.__activeRightSidePanel = window.__activeRightSidePanel || null;

// ============================================================
// localStorage helpers (per-chat panel state)
// ============================================================
function _currentChatId() {
    // window.currentChat is set by chat-list.js's switchChat / loadChatList.
    // Fall back to 'default' when not yet defined during early boot so the
    // module never throws -- the 'default' key acts as a pre-chat scratch
    // pad and the right chat-specific key takes over once bootstrap sets
    // window.currentChat.
    if (typeof window !== 'undefined' && window.currentChat) {
        return window.currentChat;
    }
    if (typeof currentChat !== 'undefined' && currentChat) {
        return currentChat;
    }
    return 'default';
}

function _stateKey() {
    // Concatenate so 'hr.artifactsPanelOpen' remains greppable as a prefix
    // for tooling that scans the codebase for localStorage keys.
    return 'hr.artifactsPanelOpen' + '.' + _currentChatId();
}

function _readPersistedOpen() {
    try {
        return localStorage.getItem(_stateKey()) === 'true';
    } catch (e) {
        return false;
    }
}

function _writePersistedOpen(open) {
    try {
        localStorage.setItem(_stateKey(), open ? 'true' : 'false');
    } catch (e) {
        // localStorage unavailable (Safari private mode, quota exceeded):
        // swallow; in-memory state is still authoritative for this session.
    }
}

function _readPersistedWidth() {
    try {
        const raw = localStorage.getItem('hr.artifactsPanelWidth');
        if (raw === null) return null;
        const value = parseInt(raw, 10);
        if (!Number.isFinite(value)) return null;
        return value;
    } catch (e) {
        return null;
    }
}

function _writePersistedWidth(widthPx) {
    try {
        localStorage.setItem('hr.artifactsPanelWidth', String(widthPx));
    } catch (e) {
        // see _writePersistedOpen
    }
}

// ============================================================
// Geometry helpers
// ============================================================
function _availableRightOfHandle() {
    // The wrapper's clientWidth measures the chat-area-plus-artifact region.
    // If the wrapper isn't mounted yet (boot ordering), fall back to a
    // safe default that won't open the panel.
    const wrapper = document.getElementById('chat-and-artifact-wrapper');
    if (!wrapper) return 0;
    return wrapper.clientWidth;
}

function _computeDefaultWidth() {
    const available = _availableRightOfHandle();
    const desired = Math.round(available * 0.30);
    return Math.min(PANEL_MAX_WIDTH, Math.max(PANEL_MIN_WIDTH, desired));
}

function _computeClampedWidth(proposed) {
    const available = _availableRightOfHandle();
    // Panel takes up to `wrapper_width - splitter_width`; chat fills the
    // remainder via flex (down to 0 if needed). LA revision 2026-05-22:
    // no longer reserves a CHAT_MIN_WIDTH floor -- chat shrinks freely
    // so the panel can always open and push the chat aside.
    const dynamicMax = Math.min(
        PANEL_MAX_WIDTH,
        Math.max(PANEL_MIN_WIDTH, available - 4),
    );
    return Math.min(dynamicMax, Math.max(PANEL_MIN_WIDTH, proposed));
}

// ============================================================
// DOM application
// ============================================================
function _applyVisibleState() {
    const panel = document.getElementById('artifacts-sidebar');
    const wrapper = document.getElementById('chat-and-artifact-wrapper');
    const btn = document.getElementById('toggle-artifacts');
    if (!panel || !wrapper) return;

    if (_visible) {
        const persistedWidth = _readPersistedWidth();
        const desired = persistedWidth !== null
            ? _computeClampedWidth(persistedWidth)
            : _computeDefaultWidth();
        panel.style.width = desired + 'px';
        panel.hidden = false;
        panel.classList.remove('hidden');
        wrapper.classList.remove('no-artifacts');
        window.__activeRightSidePanel = 'artifacts';
        if (btn) {
            // Sprint 12.7 HOTFIX-artifacts-toggle-color (LA verbatim
            // 2026-05-22: "purple when open and grayed out when
            // closed").  The visual transition lives entirely in
            // js/components/artifacts-sidebar.css via the
            // #toggle-artifacts[aria-pressed="true"] rule (which beats
            // the generic .chip[aria-pressed="true"] zinc-800 rule).
            // JS only needs to toggle aria-pressed; CSS does the rest.
            // Prior Tailwind classList.add('bg-purple-600') was silently
            // overridden by chip.css:28's pressed-state rule.
            btn.setAttribute('aria-pressed', 'true');
            btn.classList.remove('bg-purple-500', 'bg-purple-600', 'bg-gray-600', 'text-gray-300', 'text-white');
        }
    } else {
        panel.hidden = true;
        panel.classList.add('hidden');
        wrapper.classList.add('no-artifacts');
        if (window.__activeRightSidePanel === 'artifacts') {
            window.__activeRightSidePanel = null;
        }
        if (btn) {
            btn.setAttribute('aria-pressed', 'false');
            btn.classList.remove('bg-purple-500', 'bg-purple-600', 'bg-gray-600', 'text-white', 'text-gray-300');
        }
    }
}

// ============================================================
// Public state-machine API
// ============================================================
function openArtifactPanel() {
    // LA revision 2026-05-22: panel ALWAYS opens; chat shrinks via flex
    // (no viewport-too-narrow refusal). Single-slot mutual exclusion still
    // applies -- close any other right-side panel first.
    if (window.__activeRightSidePanel && window.__activeRightSidePanel !== 'artifacts') {
        const closer = window['close' + window.__activeRightSidePanel + 'Panel'];
        if (typeof closer === 'function') {
            try { closer(); } catch (e) { /* swallow */ }
        }
    }
    _visible = true;
    _writePersistedOpen(true);
    _applyVisibleState();
    // refreshArtifacts is the project's data-fetch entry.
    if (typeof refreshArtifacts === 'function') {
        try { refreshArtifacts(); } catch (e) { /* swallow; UI is open even if fetch fails */ }
    }
}

function closeArtifactPanel() {
    // LA revision 2026-05-22: per-chat state model. Every close persists
    // 'false' to the current chat's key. The prior persistIntent parameter
    // (previously used by chat-list.js to close transiently without writing
    // to localStorage) is no longer needed -- chat-switch now applies the
    // new chat's state instead of closing.
    _visible = false;
    _writePersistedOpen(false);
    _applyVisibleState();
}

function toggleArtifactPanel() {
    if (_visible) {
        closeArtifactPanel();
    } else {
        openArtifactPanel();
    }
}

function _handleViewportResize() {
    // LA revision 2026-05-22: no longer auto-closes on narrow viewport.
    // Instead, re-clamps the visible panel's width to fit the new wrapper
    // dimensions so the panel never exceeds available space.
    if (_resizeDebounceTimer !== null) {
        clearTimeout(_resizeDebounceTimer);
    }
    _resizeDebounceTimer = setTimeout(function () {
        _resizeDebounceTimer = null;
        if (!_visible) return;
        const panel = document.getElementById('artifacts-sidebar');
        if (!panel) return;
        const current = parseInt(panel.style.width, 10) || panel.offsetWidth;
        const clamped = _computeClampedWidth(current);
        if (clamped !== current) {
            panel.style.width = clamped + 'px';
            _writePersistedWidth(clamped);
        }
    }, RESIZE_DEBOUNCE_MS);
}

function applyArtifactPanelForCurrentChat() {
    // Per-chat state apply: read the current chat's persisted open state
    // and update the in-memory + DOM state to match. Called from:
    //   * The IIFE's deferred initial apply on bootstrap.
    //   * chat-list.js::switchChat() after currentChat is updated.
    //   * (Future callers that change window.currentChat.)
    // Idempotent: re-applying the same state is a no-op DOM change.
    const wantsOpen = _readPersistedOpen();
    if (wantsOpen) {
        _visible = true;
        _applyVisibleState();
        if (typeof refreshArtifacts === 'function') {
            try { refreshArtifacts(); } catch (e) { /* swallow */ }
        }
    } else {
        _visible = false;
        _applyVisibleState();
    }
}

// ============================================================
// Initialize: wire toggle button + viewport listener + deferred apply
// ============================================================
(function _initArtifactsSidebar() {
    if (typeof document === 'undefined') return;
    const wire = function () {
        const btn = document.getElementById('toggle-artifacts');
        if (btn && !btn.dataset.artifactsBound) {
            btn.dataset.artifactsBound = '1';
            btn.addEventListener('click', toggleArtifactPanel);
        }
        window.addEventListener('resize', _handleViewportResize);

        // Initial state apply: per-chat keys require currentChat to be set
        // by chat-list.js bootstrap before applyArtifactPanelForCurrentChat
        // reads the right localStorage key. Poll briefly (max ~1.5s) for
        // window.currentChat to be defined; chat-list.js's switchChat will
        // also call apply explicitly once the saved chat is restored.
        let attempts = 0;
        const tryApply = function () {
            if (typeof window !== 'undefined' && window.currentChat) {
                applyArtifactPanelForCurrentChat();
                return;
            }
            if (attempts++ < 30) {
                setTimeout(tryApply, 50);
            } else {
                // Bootstrap timed out -- apply with the 'default' fallback
                // key so the panel reflects whatever the user last did
                // before currentChat was wired. chat-list.js's switchChat
                // will re-apply with the right key once it runs.
                applyArtifactPanelForCurrentChat();
            }
        };
        setTimeout(tryApply, 0);
    };
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', wire, { once: true });
    } else {
        wire();
    }
})();

// ================================================================
// Preserved: data-fetch + render helpers (refreshArtifacts is the
// project's existing data-fetch entry; spec's 'loadArtifacts' refers
// to this function generically; DOM contract for #artifacts-content,
// #artifacts-count, #artifacts-path is unchanged).
// ================================================================
async function refreshArtifacts() {
    const content = document.getElementById('artifacts-content');
    const countBadge = document.getElementById('artifacts-count');
    const pathDisplay = document.getElementById('artifacts-path');

    content.innerHTML = '<div class="text-center py-6"><i class="fa-solid fa-spinner fa-spin text-xl text-purple-400"></i></div>';

    try {
        const response = await fetch('/api/artifacts?chat=' + encodeURIComponent(currentChat));
        const data = await response.json();

        // Update path display
        if (pathDisplay && data.chat_id) {
            pathDisplay.textContent = `.pinpals/${data.chat_id}/`;
        }

        if (!data.artifacts || data.artifacts.length === 0) {
            countBadge.textContent = '0';
            content.innerHTML = '<div class="text-center text-gray-500 py-6"><i class="fa-solid fa-cube text-2xl mb-2 text-purple-400/30"></i><p class="text-xs">No artifacts yet</p></div>';
            return;
        }

        countBadge.textContent = data.artifacts.length;
        content.innerHTML = data.artifacts.map(a => renderArtifactListItem(a)).join('');
    } catch (e) {
        console.error('[Artifacts] Error:', e);
        content.innerHTML = '<div class="text-center text-red-400 py-6 text-xs">Failed to load</div>';
    }
}

function renderArtifactListItem(artifact) {
    const icons = {
        task: 'fa-list-check text-green-400',
        plan: 'fa-map text-blue-400',
        walkthrough: 'fa-route text-amber-400',
        document: 'fa-file-lines text-gray-400'
    };
    const icon = icons[artifact.type] || icons.document;
    const path = artifact.path.replace(/\\/g, '/').replace(/'/g, "\\'");
    const title = artifact.title || artifact.filename;

    return `
        <div class="flex items-center px-2 py-1.5 rounded hover:bg-purple-500/10 cursor-pointer group transition-colors"
             onclick="openArtifactFile('${path}')" title="${artifact.filename}">
            <i class="fa-solid ${icon} text-sm w-5 flex-shrink-0"></i>
            <span class="ml-2 text-sm text-gray-300 truncate group-hover:text-white">${title}</span>
        </div>
    `;
}

function openArtifactFile(path) {
    closeArtifactPanel();
    openFileInEditor(path);
}

// Keyboard shortcut: Ctrl+Shift+A to toggle artifacts
document.addEventListener('keydown', function (e) {
    if (e.ctrlKey && e.shiftKey && e.key === 'A') {
        e.preventDefault();
        toggleArtifactPanel();
    }
});

// PHASE 35.2: Render task artifact with interactive checkboxes
function renderTaskArtifact(filepath, content) {
    const container = document.getElementById('task-content');
    const lines = content.split('\n');
    let html = '';
    let lineNumber = 0;

    for (const line of lines) {
        lineNumber++;
        const trimmed = line.trim();

        // Title (# heading)
        if (trimmed.startsWith('# ')) {
            html += `<h1 class="text-xl font-bold text-white mb-4 flex items-center">
                <i class="fa-solid fa-list-check text-green-400 mr-3"></i>${trimmed.slice(2)}
            </h1>`;
        }
        // Subheading (## heading)
        else if (trimmed.startsWith('## ')) {
            html += `<h2 class="text-lg font-semibold text-gray-300 mt-4 mb-2">${trimmed.slice(3)}</h2>`;
        }
        // Checkbox items - unchecked
        else if (trimmed.startsWith('- [ ]')) {
            const text = trimmed.slice(6);
            const indent = (line.length - line.trimStart().length) / 2;
            html += `<div class="flex items-start py-1 hover:bg-white/5 rounded px-2 cursor-pointer group" style="padding-left: ${indent * 16}px"
                         onclick="toggleTaskCheckbox('${filepath.replace(/'/g, "\\'")}', ${lineNumber})">
                <input type="checkbox" class="mt-1 mr-3 w-4 h-4 accent-green-500 cursor-pointer" onclick="event.stopPropagation(); toggleTaskCheckbox('${filepath.replace(/'/g, "\\'")}', ${lineNumber})">
                <span class="text-gray-300 group-hover:text-white">${escapeTaskHtml(text)}</span>
            </div>`;
        }
        // Checkbox items - checked
        else if (trimmed.startsWith('- [x]') || trimmed.startsWith('- [X]')) {
            const text = trimmed.slice(6);
            const indent = (line.length - line.trimStart().length) / 2;
            html += `<div class="flex items-start py-1 hover:bg-white/5 rounded px-2 cursor-pointer group" style="padding-left: ${indent * 16}px"
                         onclick="toggleTaskCheckbox('${filepath.replace(/'/g, "\\'")}', ${lineNumber})">
                <input type="checkbox" checked class="mt-1 mr-3 w-4 h-4 accent-green-500 cursor-pointer" onclick="event.stopPropagation(); toggleTaskCheckbox('${filepath.replace(/'/g, "\\'")}', ${lineNumber})">
                <span class="text-gray-500 line-through group-hover:text-gray-400">${escapeTaskHtml(text)}</span>
            </div>`;
        }
        // In-progress checkbox
        else if (trimmed.startsWith('- [/]')) {
            const text = trimmed.slice(6);
            const indent = (line.length - line.trimStart().length) / 2;
            html += `<div class="flex items-start py-1 hover:bg-white/5 rounded px-2 cursor-pointer group" style="padding-left: ${indent * 16}px"
                         onclick="toggleTaskCheckbox('${filepath.replace(/'/g, "\\'")}', ${lineNumber})">
                <div class="mt-1 mr-3 w-4 h-4 border-2 border-amber-500 rounded flex items-center justify-center cursor-pointer">
                    <i class="fa-solid fa-minus text-amber-500 text-[8px]"></i>
                </div>
                <span class="text-amber-300 group-hover:text-amber-200">${escapeTaskHtml(text)}</span>
            </div>`;
        }
        // Blockquote
        else if (trimmed.startsWith('>')) {
            html += `<div class="text-gray-500 text-sm italic border-l-2 border-gray-600 pl-3 my-2">${escapeTaskHtml(trimmed.slice(1).trim())}</div>`;
        }
        // Regular text (non-empty)
        else if (trimmed && !trimmed.startsWith('---') && !trimmed.startsWith('*')) {
            html += `<p class="text-gray-400 text-sm my-1">${escapeTaskHtml(trimmed)}</p>`;
        }
    }

    // Add edit button at bottom
    html += `<div class="mt-6 pt-4 border-t border-gray-700 flex justify-end">
        <button onclick="openTaskInEditor('${filepath.replace(/'/g, "\\'")}')"
                class="px-3 py-1.5 bg-gray-700 hover:bg-gray-600 rounded text-xs text-gray-300 flex items-center">
            <i class="fa-solid fa-code mr-2"></i> Edit Raw
        </button>
    </div>`;

    container.innerHTML = html;
}

function escapeTaskHtml(text) {
    return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

async function toggleTaskCheckbox(filepath, lineNumber) {
    try {
        const response = await fetch('/api/artifact/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: filepath, line: lineNumber })
        });

        if (response.ok) {
            // Reload the task viewer
            await openFileInEditor(filepath);
            // Refresh artifacts sidebar if open (new state machine: gated by _visible)
            if (_visible) refreshArtifacts();
        } else {
            const data = await response.json();
            showToast('Toggle failed: ' + (data.error || 'Unknown error'), 'error');
        }
    } catch (e) {
        showToast('Toggle error: ' + e.message, 'error');
    }
}

function openTaskInEditor(filepath) {
    // Switch to Monaco editor view
    const taskViewer = document.getElementById('task-viewer');
    const monacoContainer = document.getElementById('monaco-container');
    taskViewer.classList.add('hidden');
    monacoContainer.classList.remove('hidden');

    // Reload file in Monaco
    fetch(`/api/files/read?path=${encodeURIComponent(filepath)}&t=${Date.now()}`)
        .then(r => r.json())
        .then(data => {
            editorInstance.setValue(data.content);
            monaco.editor.setModelLanguage(editorInstance.getModel(), 'markdown');
            document.getElementById('lang-status').textContent = 'Markdown';
        });
}

// ── Window Exposures ──
window.openArtifactPanel = openArtifactPanel;
window.closeArtifactPanel = closeArtifactPanel;
window.toggleArtifactPanel = toggleArtifactPanel;
window.applyArtifactPanelForCurrentChat = applyArtifactPanelForCurrentChat;

// Backward-compat aliases for the relocated panel's inner onclick handlers
// (closeArtifactsPanel) and the panel-header refresh button (refreshArtifacts),
// plus any other callers from prior phases.
window.toggleArtifactsPanel = toggleArtifactPanel;
window.closeArtifactsPanel = closeArtifactPanel;
window.refreshArtifacts = refreshArtifacts;
window.renderArtifactListItem = renderArtifactListItem;
window.openArtifactFile = openArtifactFile;
window.renderTaskArtifact = renderTaskArtifact;
window.escapeTaskHtml = escapeTaskHtml;
window.toggleTaskCheckbox = toggleTaskCheckbox;
window.openTaskInEditor = openTaskInEditor;

// ============================================================
// Splitter drag handlers -- mouse + keyboard
// ============================================================

function _bindSplitter() {
    const splitter = document.getElementById('chat-artifact-splitter');
    const panel = document.getElementById('artifacts-sidebar');
    if (!splitter || !panel || splitter.dataset.boundDrag) return;
    splitter.dataset.boundDrag = '1';

    let dragStartX = 0;
    let dragStartWidth = 0;

    function onMouseMove(ev) {
        const dx = dragStartX - ev.clientX; // dragging LEFT widens the panel
        const proposed = dragStartWidth + dx;
        const clamped = _computeClampedWidth(proposed);
        panel.style.width = clamped + 'px';
    }

    function onMouseUp() {
        document.removeEventListener('mousemove', onMouseMove);
        document.removeEventListener('mouseup', onMouseUp);
        splitter.classList.remove('dragging');
        panel.classList.remove('dragging');
        // Persist final width
        const finalWidth = parseInt(panel.style.width, 10);
        if (Number.isFinite(finalWidth)) {
            _writePersistedWidth(_computeClampedWidth(finalWidth));
        }
    }

    splitter.addEventListener('mousedown', function (ev) {
        if (!_visible) return;
        ev.preventDefault();
        dragStartX = ev.clientX;
        dragStartWidth = panel.offsetWidth;
        splitter.classList.add('dragging');
        panel.classList.add('dragging'); // disables width transition during drag
        document.addEventListener('mousemove', onMouseMove);
        document.addEventListener('mouseup', onMouseUp);
    });

    // Keyboard a11y: Left/Right arrows nudge by SPLITTER_KEYBOARD_NUDGE.
    splitter.addEventListener('keydown', function (ev) {
        if (!_visible) return;
        if (ev.key !== 'ArrowLeft' && ev.key !== 'ArrowRight') return;
        ev.preventDefault();
        const current = panel.offsetWidth;
        // ArrowLeft widens the panel (chat shrinks); ArrowRight narrows it.
        const delta = ev.key === 'ArrowLeft' ? SPLITTER_KEYBOARD_NUDGE : -SPLITTER_KEYBOARD_NUDGE;
        const clamped = _computeClampedWidth(current + delta);
        panel.style.width = clamped + 'px';
        _writePersistedWidth(clamped);
    });
}

// Bind once DOMContentLoaded (or immediately if the document is already ready).
if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', _bindSplitter, { once: true });
    } else {
        _bindSplitter();
    }
}

// ── Exports ──
export {
    openArtifactPanel,
    closeArtifactPanel,
    toggleArtifactPanel,
    applyArtifactPanelForCurrentChat,
    refreshArtifacts,
    openArtifactFile,
    renderTaskArtifact,
    toggleTaskCheckbox,
    openTaskInEditor
};
