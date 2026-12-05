// js/components/poll-history/revert-modal.js
// pollhistmono (2026-09-25): split out of js/components/poll-history.js,
// which stays the entry file every importer uses and publishes
// showRevertConfirmationModal on window (js/features/time-travel/
// revert-to-message.js calls it in the default shell mode). The Confirm
// Revert window: scope summary, files, artifacts, AI memory, and the
// Cancel / Confirm footer. It was one 206-line function; each section below
// is its original block, unchanged, in its own function.

// Header with the title and the X close button.
function buildRevertModalHeader() {
    const header = document.createElement('div');
    header.className = 'flex items-center justify-between p-4 border-b border-gray-700';
    header.innerHTML = `
        <h3 class="text-lg font-bold text-white">Confirm Revert</h3>
        <button class="text-gray-400 hover:text-white" onclick="document.getElementById('revert-modal-overlay').remove()">×</button>
    `;
    return header;
}

// Scope summary (which messages go), shown when the caller passes one.
function appendRevertSummarySection(body, revertSummary) {
    if (revertSummary && typeof revertSummary === 'object') {
        const summarySection = document.createElement('div');
        summarySection.className = 'p-3 rounded bg-blue-900/25 border border-blue-600/40 mb-4';

        const scopeLine = revertSummary.scope_line || 'Remove selected messages after this point';
        const totalToRemove = Number.isFinite(revertSummary.messagesToRemove)
            ? revertSummary.messagesToRemove
            : null;

        summarySection.innerHTML = `
            <div class="flex items-center gap-2 text-blue-300 text-sm font-semibold">
                <i class="fa-solid fa-rotate-left"></i>
                <span>${revertSummary.title || 'Revert Scope'}</span>
            </div>
            <p class="text-blue-200/90 text-xs mt-1 pl-6">${scopeLine}</p>
            ${totalToRemove !== null ? `<p class="text-blue-200/80 text-xs mt-1 pl-6">${totalToRemove} message(s) will be removed</p>` : ''}
        `;

        body.appendChild(summarySection);
    }
}

// File section header and file list.
function appendRevertFileSection(body, impactList) {
    // File section header
    const fileHeader = document.createElement('div');
    fileHeader.className = 'text-xs text-gray-400 font-semibold mb-2 flex items-center gap-1';
    fileHeader.innerHTML = `<i class="fa-solid fa-folder"></i> Files (${impactList.length}):`;
    body.appendChild(fileHeader);

    // File list
    const fileList = document.createElement('div');
    fileList.className = 'space-y-2 mb-4';

    if (impactList.length === 0) {
        fileList.innerHTML = '<p class="text-gray-500 text-sm pl-4">No file changes detected</p>';
    } else {
        impactList.forEach(item => {
            const fileItem = document.createElement('div');
            fileItem.className = 'flex items-center gap-2 text-sm p-2 rounded bg-gray-800';

            let iconClass = '';
            let textClass = '';
            let badgeHtml = '';

            if (item.action === 'DELETE') {
                iconClass = 'fa-trash text-red-400';
                textClass = 'text-red-300';
                badgeHtml = '<span class="ml-auto text-xs text-red-400 font-mono">Deleted</span>';
            } else {
                iconClass = 'fa-history text-blue-400';
                textClass = 'text-blue-300';
                if (item.stats) {
                    badgeHtml = `<span class="ml-auto text-xs text-green-400 font-mono">${item.stats}</span>`;
                } else {
                    badgeHtml = '<span class="ml-auto text-xs text-blue-400 font-mono">Reverted</span>';
                }
            }

            fileItem.innerHTML = `
                <i class="fa-solid ${iconClass}"></i>
                <span class="${textClass} font-mono flex-1 truncate" title="${item.file}">${item.file}</span>
                ${badgeHtml}
            `;

            fileList.appendChild(fileItem);
        });
    }

    body.appendChild(fileList);
}

// Artifact section
function appendRevertArtifactSection(body, artifactsAffected) {
    if (artifactsAffected && artifactsAffected.count > 0) {
        const artifactHeader = document.createElement('div');
        artifactHeader.className = 'text-xs text-gray-400 font-semibold mb-2 flex items-center gap-1';
        artifactHeader.innerHTML = '<i class="fa-solid fa-file-circle-xmark"></i> Artifacts:';
        body.appendChild(artifactHeader);

        const artifactSection = document.createElement('div');
        artifactSection.className = 'p-3 rounded bg-red-900/20 border border-red-600/40 mb-4';

        const artifactItems = Array.isArray(artifactsAffected.artifacts)
            ? artifactsAffected.artifacts
            : [];

        let artifactListHtml = '';
        if (artifactItems.length > 0) {
            artifactListHtml = artifactItems.map(item => {
                const artifactPath = item && item.file ? item.file : 'artifact';
                const artifactAction = item && item.action ? String(item.action).toUpperCase() : 'SYNC';
                const isDelete = artifactAction === 'DELETE';
                return `
                    <div class="flex items-center gap-2 text-sm mt-2">
                        <i class="fa-solid ${isDelete ? 'fa-trash text-red-400' : 'fa-rotate-left text-blue-400'}"></i>
                        <span class="${isDelete ? 'text-red-300' : 'text-blue-300'} font-mono flex-1 truncate" title="${artifactPath}">${artifactPath}</span>
                        <span class="text-xs ${isDelete ? 'text-red-400' : 'text-blue-400'} font-mono">${isDelete ? 'Deleted' : 'Restored'}</span>
                    </div>
                `;
            }).join('');
        }

        artifactSection.innerHTML = `
            <div class="flex items-center gap-2 text-red-400 text-sm">
                <i class="fa-solid fa-exclamation-triangle"></i>
                <span>${artifactsAffected.count} artifact file(s) will be synced to this point</span>
            </div>
            <p class="text-red-300/80 text-xs mt-1 pl-6">Artifacts created after this point are deleted; earlier artifact versions are restored from checkpoints.</p>
            ${artifactListHtml}
        `;
        body.appendChild(artifactSection);
    }
}

// PROMPT 4E: AI Memory section
function appendRevertMemorySection(body, checkpointsAffected) {
    if (checkpointsAffected && checkpointsAffected.count > 0) {
        const aiHeader = document.createElement('div');
        aiHeader.className = 'text-xs text-gray-400 font-semibold mb-2 flex items-center gap-1';
        aiHeader.innerHTML = '<i class="fa-solid fa-brain"></i> AI Memory:';
        body.appendChild(aiHeader);

        const aiSection = document.createElement('div');
        aiSection.className = 'p-3 rounded bg-amber-900/30 border border-amber-600/40';
        aiSection.innerHTML = `
            <div class="flex items-center gap-2 text-amber-400 text-sm">
                <i class="fa-solid fa-exclamation-triangle"></i>
                <span>${checkpointsAffected.count} checkpoint(s) after this point</span>
            </div>
            <p class="text-amber-300/80 text-xs mt-1 pl-6">AI will remember only up to here</p>
        `;
        body.appendChild(aiSection);
    }
}

// Footer - buttons
function buildRevertModalFooter() {
    const footer = document.createElement('div');
    footer.className = 'flex items-center justify-end gap-2 p-4 border-t border-gray-700';
    footer.innerHTML = `
        <button id="revert-cancel-btn" class="px-4 py-2 text-sm font-medium text-gray-300 hover:text-white bg-gray-800 hover:bg-gray-700 rounded transition">
            Cancel (esc)
        </button>
        <button id="revert-confirm-btn" class="px-4 py-2 text-sm font-medium text-white bg-blue-600 hover:bg-blue-500 rounded transition">
            Confirm
        </button>
    `;
    return footer;
}

// Event listeners: Cancel, Confirm, Escape, and a click on the backdrop.
function wireRevertModal(modalOverlay, onConfirm) {
    document.getElementById('revert-cancel-btn').addEventListener('click', () => {
        modalOverlay.remove();
    });

    document.getElementById('revert-confirm-btn').addEventListener('click', () => {
        modalOverlay.remove();
        onConfirm();
    });

    // ESC key to cancel
    const escHandler = (e) => {
        if (e.key === 'Escape') {
            modalOverlay.remove();
            document.removeEventListener('keydown', escHandler);
        }
    };
    document.addEventListener('keydown', escHandler);

    // Click outside to cancel
    modalOverlay.addEventListener('click', (e) => {
        if (e.target === modalOverlay) {
            modalOverlay.remove();
        }
    });
}

// ========== PHASE 6: TIME TRAVEL ==========
// Show revert confirmation modal with file/artifact impact preview
// PROMPT 4E: Added checkpointsAffected parameter for AI memory display
function showRevertConfirmationModal(impactList, onConfirm, checkpointsAffected = null, artifactsAffected = null, revertSummary = null) {
    // Create modal overlay
    const modalOverlay = document.createElement('div');
    modalOverlay.id = 'revert-modal-overlay';
    modalOverlay.className = 'fixed inset-0 bg-black bg-opacity-60 flex items-center justify-center z-50';
    modalOverlay.style.backdropFilter = 'blur(2px)';

    // Create modal content
    const modalContent = document.createElement('div');
    modalContent.className = 'bg-gray-900 border border-gray-700 rounded-lg shadow-2xl max-w-md w-full mx-4';
    modalContent.style.maxHeight = '80vh';
    modalContent.style.display = 'flex';
    modalContent.style.flexDirection = 'column';

    // Header
    const header = buildRevertModalHeader();

    // Body - scrollable file list
    const body = document.createElement('div');
    body.className = 'p-4 overflow-y-auto';
    body.style.flex = '1';

    const description = document.createElement('p');
    description.className = 'text-gray-300 text-sm mb-4';
    description.textContent = 'Reverting will sync project files, AI artifacts, and memory back to this point:';
    body.appendChild(description);

    appendRevertSummarySection(body, revertSummary);
    appendRevertFileSection(body, impactList);
    appendRevertArtifactSection(body, artifactsAffected);
    appendRevertMemorySection(body, checkpointsAffected);

    // Footer - buttons
    const footer = buildRevertModalFooter();

    // Assemble modal
    modalContent.appendChild(header);
    modalContent.appendChild(body);
    modalContent.appendChild(footer);
    modalOverlay.appendChild(modalContent);
    document.body.appendChild(modalOverlay);

    // Event listeners
    wireRevertModal(modalOverlay, onConfirm);
}

export {
    showRevertConfirmationModal,
    buildRevertModalHeader,
    appendRevertSummarySection,
    appendRevertFileSection,
    appendRevertArtifactSection,
    appendRevertMemorySection,
    buildRevertModalFooter,
    wireRevertModal,
};
