// js/components/editor-pane.js
// T6.6: Editor Pane — Monaco initialization, file viewing, saving, diff viewer
// Extracted from index.html lines 6361–7152
// persona b2: the outside-change poll moved to editor-external-sync.js; a persona's
// file (persona-files.js) is opened, saved and badged by its own module.
import { reloadMonacoEntryFromDisk, pollExternalMonacoFileChanges, startExternalMonacoSyncLoop } from './editor-external-sync.js';

// ================================================================
// STATE VARIABLES
// ================================================================
let editorInstance = null;
let currentOpenFile = null;
let isProgrammaticEditorUpdate = false;

// Live sync state for Monaco models opened in this session.
// key = normalized path, value = { path, model, dirty, exists, mtimeNs, size, pendingExternalSig }
const openMonacoFileModels = new Map();

let diffEditorInstance = null;
let isDiffViewActive = false;

// Expose state to window for access by index.html and other modules
Object.defineProperty(window, 'editorInstance', {
    get: () => editorInstance,
    set: (v) => { editorInstance = v; },
    configurable: true
});
Object.defineProperty(window, 'currentOpenFile', {
    get: () => currentOpenFile,
    set: (v) => { currentOpenFile = v; },
    configurable: true
});
Object.defineProperty(window, 'isDiffViewActive', {
    get: () => isDiffViewActive,
    set: (v) => { isDiffViewActive = v; },
    configurable: true
});

// ================================================================
// CORE FUNCTIONS
// ================================================================

function normalizeEditorPath(path) {
    return String(path || '').replace(/\\/g, '/').replace(/^\.\//, '').toLowerCase();
}

function isEditorPathMatch(pathA, pathB) {
    const a = normalizeEditorPath(pathA);
    const b = normalizeEditorPath(pathB);
    if (!a || !b) return false;
    return a === b || a.endsWith('/' + b) || b.endsWith('/' + a.split('/').pop());
}

function getOpenMonacoEntry(filePath) {
    return openMonacoFileModels.get(normalizeEditorPath(filePath));
}

function syncModifiedBadge() {
    if (window.PersonaFiles && window.PersonaFiles.owns(currentOpenFile)) return window.PersonaFiles.syncBadge();
    const badge = document.getElementById('file-modified');
    if (!badge) return;
    const activeEntry = getOpenMonacoEntry(currentOpenFile);
    if (activeEntry && activeEntry.dirty) {
        badge.classList.remove('hidden');
    } else {
        badge.classList.add('hidden');
    }
}

function withProgrammaticEditorUpdate(callback) {
    isProgrammaticEditorUpdate = true;
    try {
        return callback();
    } finally {
        isProgrammaticEditorUpdate = false;
    }
}

// Initialize Monaco Editor
require.config({ paths: { 'vs': 'https://cdnjs.cloudflare.com/ajax/libs/monaco-editor/0.36.1/min/vs' } });
require(['vs/editor/editor.main'], function () {
    editorInstance = monaco.editor.create(document.getElementById('monaco-container'), {
        value: [
            '// Welcome to Pin-Pals — HyperRelay IDE',
            '// Select a file from the Explorer to begin.',
            '// Press ? for keyboard shortcuts.',
        ].join('\n'),
        language: 'javascript',
        theme: 'vs-dark',
        automaticLayout: true,
        minimap: { enabled: true, scale: 0.75 },
        fontSize: 14,
        fontFamily: 'Consolas, "Courier New", monospace',
        scrollBeyondLastLine: false,
        renderWhitespace: 'selection',
        padding: { top: 10 }
    });

    // NOTE: window.editorInstance exposure is handled by Object.defineProperty above

    // Track file modifications
    editorInstance.onDidChangeModelContent(() => {
        if (!currentOpenFile || isProgrammaticEditorUpdate) return;
        const activeEntry = getOpenMonacoEntry(currentOpenFile);
        if (activeEntry) {
            activeEntry.dirty = true;
        }
        syncModifiedBadge();
    });

    editorInstance.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, function () {
        saveCurrentFile();
    });

    // Load file tree after editor is ready
    window.loadFileTree();
    startExternalMonacoSyncLoop();

    setTimeout(async function () {
        try {
            var resp = await fetch('/api/project/ui-state');
            if (!resp.ok) return;
            var uiState = await resp.json();
            var saved = uiState.lastOpenFile || null;

            // A restore is not a request (phoneparity-ui): it never replaces a
            // file opened while it was on its way, and it says it is a restore
            // so the phone shell does not change screens for it.
            // TODO: EXTRACT -- this file is past the sec-9 soft line.
            if (saved && !currentOpenFile && typeof window.openFileInEditor === 'function') {
                window.openFileInEditor(saved, { restore: true }).catch(function () {
                    if (window.welcomeOverlay && typeof window.welcomeOverlay.show === 'function') {
                        window.welcomeOverlay.show();
                    }
                });
            }
        } catch (e) {}
    }, 100);
});

// ==========================================
// PHASE 30.5: MONACO DIFF EDITOR
// ==========================================

/**
 * Show staged file diff in Monaco DiffEditor.
 * Fetches original + staged content and displays an inline diff view.
 *
 * @param {string} filepath - Relative file path
 * @param {string} originalContent - Original (disk) content
 * @param {string} stagedContent - Staged (proposed) content
 * @param {string} lang - Monaco language ID
 */
function showDiffView(filepath, originalContent, stagedContent, lang) {
    const monacoContainer = document.getElementById('monaco-container');
    const diffContainer = document.getElementById('monaco-diff-container');
    const diffBadge = document.getElementById('diff-view-badge');

    // Hide regular editor, show diff container
    monacoContainer.classList.add('hidden');
    diffContainer.classList.remove('hidden');
    if (diffBadge) diffBadge.classList.remove('hidden');

    // Hide other viewers
    document.getElementById('image-viewer').classList.add('hidden');
    document.getElementById('binary-viewer').classList.add('hidden');
    document.getElementById('task-viewer').classList.add('hidden');

    // Lazy-create the diff editor
    if (!diffEditorInstance) {
        diffEditorInstance = monaco.editor.createDiffEditor(diffContainer, {
            theme: 'vs-dark',
            automaticLayout: true,
            renderSideBySide: false,
            minimap: { enabled: false },
            fontSize: 14,
            fontFamily: 'Consolas, "Courier New", monospace',
            scrollBeyondLastLine: false,
            readOnly: true,
            renderWhitespace: 'selection',
            padding: { top: 10 },
            originalEditable: false,
            useInlineViewWhenSpaceIsLimited: true,
        });
    }

    // Dispose previous models to prevent memory leaks
    const prevModel = diffEditorInstance.getModel();
    if (prevModel) {
        if (prevModel.original) prevModel.original.dispose();
        if (prevModel.modified) prevModel.modified.dispose();
    }

    // Create models with the correct language
    const originalModel = monaco.editor.createModel(originalContent || '', lang || 'plaintext');
    const modifiedModel = monaco.editor.createModel(stagedContent || '', lang || 'plaintext');

    diffEditorInstance.setModel({
        original: originalModel,
        modified: modifiedModel,
    });

    isDiffViewActive = true;
    console.log('[Phase 30.5] Diff view activated for:', filepath);
}

/**
 * Exit diff view and return to regular Monaco editor.
 * Called by the "Diff View" badge click or when opening a non-staged file.
 */
function exitDiffView() {
    const monacoContainer = document.getElementById('monaco-container');
    const diffContainer = document.getElementById('monaco-diff-container');
    const diffBadge = document.getElementById('diff-view-badge');

    diffContainer.classList.add('hidden');
    monacoContainer.classList.remove('hidden');
    if (diffBadge) diffBadge.classList.add('hidden');

    // Dispose old models to prevent memory leaks
    if (diffEditorInstance) {
        const model = diffEditorInstance.getModel();
        if (model) {
            if (model.original) model.original.dispose();
            if (model.modified) model.modified.dispose();
        }
    }

    isDiffViewActive = false;
    console.log('[Phase 30.5] Diff view deactivated');
}

// ==========================================
// ANTIGRAVITY WIDGET HANDLERS
// ==========================================

// Handler for "Save" button in File Widgets
async function saveFileFromWidget(btn, encodedPath, widgetId, messageId) {
    const filepath = decodeURIComponent(encodedPath);

    // Find content element - try both old and new ID formats
    let contentElement = document.getElementById(widgetId + '-content');
    if (!contentElement) {
        // Try finding by data attribute in parent widget
        const widget = btn.closest('.file-widget');
        if (widget) {
            const contentId = widget.querySelector('[id*="-content"]')?.id;
            if (contentId) contentElement = document.getElementById(contentId);
        }
    }

    if (!contentElement) {
        showToast('Error: Content not found', 'error');
        return;
    }

    const content = contentElement.textContent;

    // Visual feedback
    btn.innerHTML = '<i class="fa-solid fa-circle-notch fa-spin"></i> Saving...';
    btn.disabled = true;

    try {
        // STEP 1: Fetch OLD content BEFORE saving (for revert tracking)
        let oldContent = '';
        try {
            const oldResponse = await fetch(`/api/files/read?path=${encodeURIComponent(filepath)}`);
            if (oldResponse.ok) {
                const oldData = await oldResponse.json();
                oldContent = oldData.content || '';
            }
        } catch (e) {
            console.log('New file - no old content');
        }

        // STEP 2: Save the new content WITH MESSAGE_ID for checkpoint
        console.log('[CHECKPOINT] Saving file with message_id:', messageId);

        const response = await (window.hrProjectFetch || fetch)('/api/files/write', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                filename: filepath,
                content: content,
                message_id: messageId  // CRITICAL: Send message_id for checkpoint
            })
        });

        // Check response.ok BEFORE parsing JSON to avoid parse errors on 404
        if (!response.ok) {
            let errorMsg = `HTTP ${response.status}`;
            try {
                const errData = await response.json();
                errorMsg = errData.error || errorMsg;
            } catch (e) { /* Non-JSON response */ }
            throw new Error(errorMsg);
        }

        const result = await response.json();

        if (response.ok) {
            // Phase 28: Save state using centralized manager
            setWidgetState(widgetId, 'applied');
            console.log('[Phase 28] File state saved:', widgetId);

            // STEP 3: Track the edit for revert functionality
            try {
                await fetch('/api/track_edit', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        chat: currentChat,
                        file: filepath,
                        old_string: oldContent,
                        new_string: content
                    })
                });
                console.log('[REVERT] Edit tracked for', filepath);
            } catch (e) {
                console.warn('Could not track edit for revert:', e);
            }

            showToast(`💾 Saved: ${filepath}`, 'success');

            // Transform to Undo button
            btn.innerHTML = '<i class="fa-solid fa-rotate-left"></i> Undo Change';
            btn.classList.remove('bg-cyan-600', 'hover:bg-cyan-500', 'save-file-btn');
            btn.classList.add('bg-gray-600', 'hover:bg-gray-500', 'undo-file-btn');
            btn.disabled = false;
            btn.title = 'Revert this specific file change';
            btn.setAttribute('data-filepath', filepath);
            btn.setAttribute('data-message-id', messageId);
            btn.onclick = null; // Remove old handler

            // Refresh file tree and UI
            window.loadFileTree();
            await refreshUI(filepath);

            // Phase 32: Check if manual relay should trigger
            if (messageId) {
                await checkManualRelayTrigger(messageId);
            }
        } else {
            throw new Error(result.error || 'Unknown error');
        }
    } catch (e) {
        console.error('Save error:', e);
        showToast(`Failed to save: ${e.message}`, 'error');
        btn.innerHTML = '<i class="fa-solid fa-exclamation-triangle"></i> Error';
        btn.classList.remove('bg-cyan-600', 'hover:bg-cyan-500');
        btn.classList.add('bg-red-600', 'hover:bg-red-500');
        btn.disabled = false;
    }
}

// Open file in Monaco editor
// Phase 34.5: Asset Browsing - Safe file viewing with type detection
async function openFileInEditor(filepath) {
    if (!editorInstance) return;
    if (window.PersonaFiles && window.PersonaFiles.owns(filepath)) return window.PersonaFiles.load(filepath);

    try {
        // Determine file type
        const ext = filepath.split('.').pop().toLowerCase();

        // Phase 34.5: Image types
        const imageExts = ['png', 'jpg', 'jpeg', 'gif', 'bmp', 'svg', 'webp', 'ico'];
        // Phase 34.5: Binary types (cannot display)
        const binaryExts = ['exe', 'dll', 'bin', 'zip', 'tar', 'gz', '7z', 'rar', 'pdf', 'pyc', 'so', 'class'];

        // Get containers
        const monacoContainer = document.getElementById('monaco-container');
        const imageViewer = document.getElementById('image-viewer');
        const binaryViewer = document.getElementById('binary-viewer');
        const activeImg = document.getElementById('active-img');
        // Hide welcome overlay when any file is opened
        if (window.welcomeOverlay) window.welcomeOverlay.hide();

        // Update tab info (common for all types)
        currentOpenFile = filepath;
        // Sprint 12.7 S7 polish (LA-directed 2026-05-18): persist the open file
        // so the editor can restore it after a page reload. The restore hook
        // fires post-Monaco-init in the require() callback below.
        fetch('/api/project/ui-state', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ lastOpenFile: filepath }),
        }).catch(function () {});
        const tabEl = document.getElementById('active-tab-name');
        tabEl.textContent = filepath.split('/').pop();
        tabEl.setAttribute('data-full-path', filepath);
        document.getElementById('breadcrumb-path').textContent = filepath.replace(/\//g, ' > ');
        document.getElementById('file-modified').classList.add('hidden');
        // Sprint 12.7 K2: notify file-eye chip + any other subscribers that the
        // active editor tab changed. Lets composer chips re-render their state.
        // phonelayout: the announcement now carries WHICH file. The phone shell
        // needs the path to label its Viewer tab, and reading it back off the
        // tab element would make a DOM node the contract. Existing listeners
        // ignore the detail and are unaffected.
        document.dispatchEvent(new CustomEvent('hr:activeFileChanged', { detail: { path: filepath } }));

        // Phase 30.5: Get diff container reference for all branches
        const diffContainer = document.getElementById('monaco-diff-container');
        const diffBadge = document.getElementById('diff-view-badge');

        if (imageExts.includes(ext)) {
            // ===== IMAGE FILE =====
            console.log('[Asset] Loading image:', filepath);

            // Hide all editors, show image viewer
            monacoContainer.classList.add('hidden');
            diffContainer.classList.add('hidden');
            if (diffBadge) diffBadge.classList.add('hidden');
            binaryViewer.classList.add('hidden');
            imageViewer.classList.remove('hidden');
            isDiffViewActive = false;

            // Set image source via /project/ route (URL-encoded for spaces)
            activeImg.src = '/project/' + encodeURIComponent(filepath) + '?t=' + Date.now();
            activeImg.alt = filepath.split('/').pop();

            document.getElementById('lang-status').textContent = 'Image';

        } else if (binaryExts.includes(ext)) {
            // ===== BINARY FILE =====
            console.log('[Asset] Binary file detected:', filepath);

            // Hide all editors, show binary warning
            monacoContainer.classList.add('hidden');
            diffContainer.classList.add('hidden');
            if (diffBadge) diffBadge.classList.add('hidden');
            imageViewer.classList.add('hidden');
            binaryViewer.classList.remove('hidden');
            isDiffViewActive = false;

            document.getElementById('lang-status').textContent = 'Binary';

        } else {
            // ===== TEXT/CODE FILE =====
            const taskViewer = document.getElementById('task-viewer');

            // Determine language early (needed for both regular and diff views)
            const langMap = {
                'py': 'python', 'js': 'javascript', 'html': 'html',
                'css': 'css', 'json': 'json', 'md': 'markdown',
                'txt': 'plaintext', 'bat': 'bat', 'ts': 'typescript',
                'jsx': 'javascript', 'tsx': 'typescript', 'xml': 'xml',
                'yaml': 'yaml', 'yml': 'yaml', 'sh': 'shell'
            };
            const lang = langMap[ext] || 'plaintext';

            // Phase 30.5: Check if file has pending staged changes
            const stagingInfo = (window.StagingManager && typeof window.StagingManager.getFileInfo === 'function')
                ? window.StagingManager.getFileInfo(filepath)
                : null;

            if (stagingInfo && stagingInfo.sessionId) {
                // ===== STAGED FILE: Show diff view =====
                console.log('[Phase 30.5] File has staged changes, fetching diff content:', filepath);

                try {
                    const stagingResp = await fetch(
                        '/api/staging/file-content?session_id=' + encodeURIComponent(stagingInfo.sessionId) +
                        '&filepath=' + encodeURIComponent(filepath) + '&t=' + Date.now()
                    );
                    const stagingData = await stagingResp.json();

                    if (stagingData.ok) {
                        // Hide all other viewers
                        imageViewer.classList.add('hidden');
                        binaryViewer.classList.add('hidden');
                        taskViewer.classList.add('hidden');

                        showDiffView(filepath, stagingData.original_content, stagingData.staged_content, lang);

                        document.getElementById('lang-status').textContent =
                            lang.charAt(0).toUpperCase() + lang.slice(1) + ' (Diff)';
                        return true;
                    }
                    // If staging API fails, fall through to regular view
                    console.warn('[Phase 30.5] Staging file-content API returned error, falling back to regular view');
                } catch (stagingErr) {
                    console.warn('[Phase 30.5] Failed to fetch staged content, falling back to regular view:', stagingErr);
                }
            }

            // ===== Regular text/code file (no staged changes or staging fetch failed) =====
            // Exit diff view if it was active
            if (isDiffViewActive) exitDiffView();

            // Fetch content from disk
            const response = await fetch(`/api/files/read?path=${encodeURIComponent(filepath)}&t=${Date.now()}`);
            // A kept unsaved buffer whose file is gone still opens, unsaved (js/components/stale-page-bar.js).
            const kept = openMonacoFileModels.get(normalizeEditorPath(filepath));
            if (!response.ok && !(kept && kept.dirty)) throw new Error('File not found');
            const data = response.ok ? await response.json() : { content: kept.model.getValue(), gone: true };

            // PHASE 35.2: Check if this is a task artifact (in .pinpals folder)
            const isTaskArtifact = filepath.includes('.pinpals') && ext === 'md' &&
                (filepath.includes('task') || data.content.includes('- [ ]') || data.content.includes('- [x]'));

            if (isTaskArtifact) {
                // ===== TASK ARTIFACT WITH INTERACTIVE CHECKBOXES =====
                imageViewer.classList.add('hidden');
                binaryViewer.classList.add('hidden');
                monacoContainer.classList.add('hidden');
                diffContainer.classList.add('hidden');
                if (diffBadge) diffBadge.classList.add('hidden');
                taskViewer.classList.remove('hidden');
                isDiffViewActive = false;

                renderTaskArtifact(filepath, data.content);
                document.getElementById('lang-status').textContent = 'Task';
            } else {
                // ===== REGULAR TEXT/CODE FILE =====
                imageViewer.classList.add('hidden');
                binaryViewer.classList.add('hidden');
                taskViewer.classList.add('hidden');
                diffContainer.classList.add('hidden');
                if (diffBadge) diffBadge.classList.add('hidden');
                monacoContainer.classList.remove('hidden');
                isDiffViewActive = false;

                // Update editor model for this file (tracked for live external sync)
                const modelKey = normalizeEditorPath(filepath);
                let modelEntry = openMonacoFileModels.get(modelKey);

                if (!modelEntry) {
                    const model = monaco.editor.createModel(data.content || '', lang);
                    modelEntry = {
                        path: filepath,
                        model,
                        dirty: false,
                        exists: true,
                        mtimeNs: Number(data.mtime_ns || 0),
                        size: Number(data.size || 0),
                        pendingExternalSig: '',
                    };
                    openMonacoFileModels.set(modelKey, modelEntry);
                } else {
                    modelEntry.path = filepath;
                    modelEntry.exists = !data.gone;

                    if (!modelEntry.dirty && modelEntry.model.getValue() !== (data.content || '')) {
                        withProgrammaticEditorUpdate(() => {
                            modelEntry.model.setValue(data.content || '');
                        });
                    }

                    modelEntry.mtimeNs = Number(data.mtime_ns || modelEntry.mtimeNs || 0);
                    modelEntry.size = Number(data.size || modelEntry.size || 0);
                    modelEntry.pendingExternalSig = '';
                }

                monaco.editor.setModelLanguage(modelEntry.model, lang);
                editorInstance.setModel(modelEntry.model);
                syncModifiedBadge();

                document.getElementById('lang-status').textContent = lang.charAt(0).toUpperCase() + lang.slice(1);
            }
        }
        return true; // Signal success to callers
    } catch (e) {
        console.error('[Asset] Failed to open file:', e);
        if (typeof showToast === 'function') showToast('Failed to open file: ' + e.message, 'error');
        // Clear stale active-tab state so file-eye chip doesn't reference a
        // non-existent file (e.g. after project switch with old localStorage).
        const tabEl = document.getElementById('active-tab-name');
        if (tabEl) {
            tabEl.textContent = '';
            tabEl.removeAttribute('data-full-path');
        }
        // phonelayout: the failure path clears the tab, so it announces an
        // EMPTY path -- that is what tells the phone shell to drop its Viewer
        // tab rather than point at a file that did not open.
        document.dispatchEvent(new CustomEvent('hr:activeFileChanged', { detail: { path: '' } }));
        return false; // Signal failure to callers
    }
}

// ========== AUTO-REFRESH UI HELPER ==========
// Refreshes the file tree and optionally reloads the active editor if the changed file matches
async function refreshUI(targetPath = null) {
    const targetPaths = Array.isArray(targetPath)
        ? targetPath.filter(Boolean)
        : (targetPath ? [targetPath] : []);
    console.log('[Sync] refreshUI called for:', targetPaths.length > 0 ? targetPaths : 'general refresh');

    // 1. Refresh File Tree (catches new/deleted files)
    await window.loadFileTree();

    // 2. Refresh Active Editor (if the changed file is the one we are looking at)
    const activeTab = document.getElementById('active-tab-name');
    const activeFile = activeTab?.getAttribute('data-full-path');

    if (targetPaths.length > 0 && activeFile) {
        const isMatch = targetPaths.some(path => isEditorPathMatch(activeFile, path));
        if (isMatch) {
            console.log(`[Sync] Reloading active file: ${activeFile}`);
            await openFileInEditor(activeFile);
        }
    }
}

// Save the currently open file in Monaco editor
async function saveCurrentFile() {
    if (window.PersonaFiles && window.PersonaFiles.owns(currentOpenFile)) return window.PersonaFiles.save();
    if (!currentOpenFile || !editorInstance) {
        showToast('No file is currently open', 'warning');
        return;
    }

    const content = editorInstance.getValue();
    const saveBtn = document.getElementById('save-file-btn');

    // Visual feedback
    const originalHTML = saveBtn.innerHTML;
    saveBtn.innerHTML = '<i class="ri-loader-4-line animate-spin"></i><span>Saving...</span>';
    saveBtn.disabled = true;

    try {
        const response = await (window.hrProjectFetch || fetch)('/api/files/write', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                filename: currentOpenFile,
                content: content,
                message_id: ''  // No message_id for manual saves
            })
        });

        const result = await response.json();

        if (response.ok) {
            showToast(`💾 Saved: ${currentOpenFile.split('/').pop()}`, 'success');

            const activeEntry = getOpenMonacoEntry(currentOpenFile);
            if (activeEntry) {
                activeEntry.dirty = false;
                activeEntry.exists = true;
                activeEntry.size = Number(result.size || activeEntry.model.getValueLength() || 0);
                activeEntry.mtimeNs = Number(result.mtime_ns || activeEntry.mtimeNs || 0);
                activeEntry.pendingExternalSig = '';
            }
            syncModifiedBadge();

            // Refresh UI to sync file tree
            await refreshUI(currentOpenFile);
        } else {
            showToast(`Failed to save: ${result.error || 'Unknown error'}`, 'error');
        }
    } catch (e) {
        console.error('Save error:', e);
        showToast(`Save error: ${e.message}`, 'error');
    } finally {
        saveBtn.innerHTML = originalHTML;
        saveBtn.disabled = false;
    }
}

// ================================================================
// WINDOW EXPOSURE — required for HTML onclick handlers and cross-module access
// ================================================================
window.normalizeEditorPath = normalizeEditorPath;
window.isEditorPathMatch = isEditorPathMatch;
window.getOpenMonacoEntry = getOpenMonacoEntry;
window.syncModifiedBadge = syncModifiedBadge;
window.withProgrammaticEditorUpdate = withProgrammaticEditorUpdate;
window.reloadMonacoEntryFromDisk = reloadMonacoEntryFromDisk;
window.pollExternalMonacoFileChanges = pollExternalMonacoFileChanges;
window.startExternalMonacoSyncLoop = startExternalMonacoSyncLoop;
window.showDiffView = showDiffView;
window.exitDiffView = exitDiffView;
window.saveFileFromWidget = saveFileFromWidget;
window.openFileInEditor = openFileInEditor;
window.refreshUI = refreshUI;
window.saveCurrentFile = saveCurrentFile;
window.hrEditorModels = openMonacoFileModels;   // the stale-page bar keeps and restores unsaved buffers

// ================================================================
// EXPORTS
// ================================================================
export {
    openMonacoFileModels, normalizeEditorPath, isEditorPathMatch, getOpenMonacoEntry, syncModifiedBadge,
    withProgrammaticEditorUpdate, reloadMonacoEntryFromDisk, pollExternalMonacoFileChanges,
    startExternalMonacoSyncLoop, showDiffView, exitDiffView, saveFileFromWidget,
    openFileInEditor, refreshUI, saveCurrentFile
};
