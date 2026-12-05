// js/components/editor-external-sync.js
// The editor's outside-change poll for the project's files: every 2 s (and on focus)
// it asks /api/files/meta about every open Monaco model and reloads one that changed
// on disk; one with unsaved edits is left as it is, with a warning. Moved out of
// editor-pane.js (persona b2) so that file stays under its size line; a persona's
// files are polled by persona-files.js through the persona routes.
import {
    openMonacoFileModels, normalizeEditorPath, isEditorPathMatch, getOpenMonacoEntry,
    syncModifiedBadge, withProgrammaticEditorUpdate,
} from './editor-pane.js';

const liveEditorSync = {
    intervalMs: 2000,
    timerId: null,
    inFlight: false,
    syncToastCooldownMs: 5000,
    lastSyncToastAt: 0,
};

async function reloadMonacoEntryFromDisk(filePath, showToastOnSync = false) {
    const entry = getOpenMonacoEntry(filePath);
    if (!entry || !entry.model) return false;

    const response = await fetch(`/api/files/read?path=${encodeURIComponent(entry.path)}&t=${Date.now()}`);
    if (!response.ok) return false;
    const data = await response.json();

    const activeKey = normalizeEditorPath(window.currentOpenFile);
    const entryKey = normalizeEditorPath(entry.path);
    const isActiveEntry =
        activeKey &&
        activeKey === entryKey &&
        window.editorInstance &&
        window.editorInstance.getModel() === entry.model;
    const viewState = isActiveEntry ? window.editorInstance.saveViewState() : null;

    withProgrammaticEditorUpdate(() => {
        entry.model.setValue(data.content || '');
    });

    entry.exists = true;
    entry.mtimeNs = Number(data.mtime_ns || 0);
    entry.size = Number(data.size || 0);
    entry.dirty = false;
    entry.pendingExternalSig = '';

    if (isActiveEntry && viewState) {
        window.editorInstance.restoreViewState(viewState);
    }
    if (isActiveEntry) {
        syncModifiedBadge();
    }

    if (showToastOnSync && typeof showToast === 'function') {
        const now = Date.now();
        if (now - liveEditorSync.lastSyncToastAt >= liveEditorSync.syncToastCooldownMs) {
            liveEditorSync.lastSyncToastAt = now;
            showToast(`↻ Synced: ${entry.path.split('/').pop()}`, 'info');
        }
    }
    return true;
}

async function pollExternalMonacoFileChanges() {
    if (liveEditorSync.inFlight || openMonacoFileModels.size === 0) return;
    liveEditorSync.inFlight = true;

    try {
        const trackedPaths = [];
        openMonacoFileModels.forEach(entry => {
            if (entry && entry.path) trackedPaths.push(entry.path);
        });

        if (trackedPaths.length === 0) return;

        const query = trackedPaths.map(p => `path=${encodeURIComponent(p)}`).join('&');
        const response = await fetch(`/api/files/meta?${query}&t=${Date.now()}`, { cache: 'no-store' });
        if (!response.ok) return;

        const payload = await response.json();
        const files = Array.isArray(payload.files) ? payload.files : [];

        for (const meta of files) {
            const key = normalizeEditorPath(meta && meta.path ? meta.path : '');
            const entry = openMonacoFileModels.get(key);
            if (!entry) continue;

            const exists = !!meta.exists;
            const mtimeNs = Number(meta.mtime_ns || 0);
            const size = Number(meta.size || 0);

            const localExists = entry.exists !== false;
            const remoteSig = `${exists ? 1 : 0}:${mtimeNs}:${size}`;
            const localSig = `${localExists ? 1 : 0}:${Number(entry.mtimeNs || 0)}:${Number(entry.size || 0)}`;

            if (remoteSig === localSig) continue;

            if (!exists) {
                entry.exists = false;
                entry.mtimeNs = 0;
                entry.size = 0;
                if (isEditorPathMatch(window.currentOpenFile, entry.path) && typeof showToast === 'function') {
                    showToast(`⚠️ File deleted on disk: ${entry.path.split('/').pop()}`, 'warning');
                }
                continue;
            }

            const isActive = isEditorPathMatch(window.currentOpenFile, entry.path);
            if (entry.dirty) {
                if (entry.pendingExternalSig !== remoteSig) {
                    entry.pendingExternalSig = remoteSig;
                    if (isActive && typeof showToast === 'function') {
                        showToast('⚠️ File changed on disk while edits remain unsaved', 'warning');
                    }
                }
                continue;
            }

            // Stash latest remote metadata before reload to prevent duplicate reload loops.
            entry.exists = true;
            entry.mtimeNs = mtimeNs;
            entry.size = size;
            await reloadMonacoEntryFromDisk(entry.path, isActive);
        }
    } catch (e) {
        console.warn('[Sync] External Monaco sync check failed:', e);
    } finally {
        liveEditorSync.inFlight = false;
    }
}

function startExternalMonacoSyncLoop() {
    if (liveEditorSync.timerId) return;
    liveEditorSync.timerId = setInterval(() => {
        pollExternalMonacoFileChanges();
    }, liveEditorSync.intervalMs);

    window.addEventListener('focus', () => {
        pollExternalMonacoFileChanges();
    });
}

export { reloadMonacoEntryFromDisk, pollExternalMonacoFileChanges, startExternalMonacoSyncLoop };
