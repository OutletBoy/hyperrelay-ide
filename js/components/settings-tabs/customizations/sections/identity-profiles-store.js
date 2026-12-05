import {
    getActiveAgentContext,
    parseJsonResponse,
    showNotification,
} from '../customizations-shared.js';

const PROFILE_DOCUMENT_CATEGORIES = ['soul', 'identity', 'memory'];

const profileLibraryState = {
    summaries: [],
    detailCache: new Map(),
    selectedProfileId: '',
    activeDocumentCategory: 'soul',
    actionMode: '',
    importPreview: null,
};

let _rerenderProfileLibrary = async () => {};

function setProfileLibraryRerender(callback) {
    _rerenderProfileLibrary = typeof callback === 'function' ? callback : async () => {};
}

function getProfileSummary(profileId) {
    return profileLibraryState.summaries.find((profile) => profile.id === profileId) || null;
}

function setSelectedProfileId(profileId) {
    const normalizedProfileId = String(profileId || '').trim();
    profileLibraryState.selectedProfileId = getProfileSummary(normalizedProfileId)?.id
        || profileLibraryState.summaries[0]?.id
        || '';
    return profileLibraryState.selectedProfileId;
}

function resetProfileLibraryActions() {
    profileLibraryState.actionMode = '';
    profileLibraryState.importPreview = null;
}

function syncIdentityProfileOptions() {
    window.setIdentityProfileOptions?.(profileLibraryState.summaries.map((profile) => ({
        id: profile.id,
        name: profile.name,
        description: profile.description,
        scope: profile.scope,
        source: profile.source,
    })));
}

async function loadProfileSummaries(force = false) {
    if (profileLibraryState.summaries.length && !force) {
        return profileLibraryState.summaries;
    }
    const response = await fetch('/api/identity/profiles');
    const payload = await parseJsonResponse(response);
    if (!response.ok || payload.ok === false) {
        throw new Error(payload.message || payload.error || 'Failed to load profile summaries');
    }
    profileLibraryState.summaries = Array.isArray(payload.profiles) ? payload.profiles : [];
    setSelectedProfileId(profileLibraryState.selectedProfileId);
    syncIdentityProfileOptions();
    return profileLibraryState.summaries;
}

async function loadProfileDetail(profileId, force = false) {
    const normalizedProfileId = String(profileId || '').trim();
    if (!normalizedProfileId) {
        return null;
    }
    if (!force && profileLibraryState.detailCache.has(normalizedProfileId)) {
        return profileLibraryState.detailCache.get(normalizedProfileId);
    }
    const response = await fetch(`/api/identity/profiles/${encodeURIComponent(normalizedProfileId)}`);
    const payload = await parseJsonResponse(response);
    if (!response.ok || payload.ok === false) {
        throw new Error(payload.message || payload.error || `Failed to load profile '${normalizedProfileId}'`);
    }
    profileLibraryState.detailCache.set(normalizedProfileId, payload.profile);
    return payload.profile;
}

async function refreshProfileLibrary(force = false) {
    await loadProfileSummaries(force);
    if (profileLibraryState.selectedProfileId) {
        await loadProfileDetail(profileLibraryState.selectedProfileId, force);
    }
}

async function rerenderProfileLibrary() {
    await _rerenderProfileLibrary();
}

function formatTimestamp(value) {
    if (!value) {
        return 'Unknown';
    }
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString();
}

function getValue(id) {
    return String(document.getElementById(id)?.value || '').trim();
}

function readImportRequest() {
    return {
        source_project_path: getValue('identity-import-source-path'),
        source_profile_id: getValue('identity-import-source-profile'),
        target_mode: getValue('identity-import-target-mode') || 'clone_new',
        target_profile_id: getValue('identity-import-target-profile'),
        bind_agent_id: getValue('identity-import-bind-agent'),
    };
}

async function handleProfileMutation(task, { successMessage, errorPrefix, afterSuccess } = {}) {
    try {
        const result = await task();
        if (typeof afterSuccess === 'function') {
            await afterSuccess(result);
        }
        if (successMessage) {
            showNotification(successMessage, 'success');
        }
        await rerenderProfileLibrary();
        return result;
    } catch (error) {
        showNotification(`${errorPrefix || 'Operation failed'}: ${error.message}`, 'error');
        return null;
    }
}

async function submitProfileCreate() {
    return handleProfileMutation(async () => {
        const response = await fetch('/api/identity/profiles/create', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                profile_id: getValue('identity-profile-create-id'),
                name: getValue('identity-profile-create-name'),
                description: getValue('identity-profile-create-description'),
            }),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to create profile');
        }
        return payload.profile;
    }, {
        successMessage: 'Profile created',
        errorPrefix: 'Create profile failed',
        afterSuccess: async (profile) => {
            resetProfileLibraryActions();
            profileLibraryState.detailCache.set(profile.id, profile);
            setSelectedProfileId(profile.id);
            await refreshProfileLibrary(true);
        },
    });
}

async function submitProfileClone() {
    return handleProfileMutation(async () => {
        const response = await fetch('/api/identity/profiles/clone', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                source_profile_id: getValue('identity-profile-clone-source'),
                target_profile_id: getValue('identity-profile-clone-target-id'),
                name: getValue('identity-profile-clone-name'),
                description: getValue('identity-profile-clone-description'),
            }),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to clone profile');
        }
        return payload.profile;
    }, {
        successMessage: 'Profile cloned',
        errorPrefix: 'Clone profile failed',
        afterSuccess: async (profile) => {
            resetProfileLibraryActions();
            profileLibraryState.detailCache.set(profile.id, profile);
            setSelectedProfileId(profile.id);
            await refreshProfileLibrary(true);
        },
    });
}

async function saveSelectedProfileDocument() {
    try {
        const profile = await loadProfileDetail(profileLibraryState.selectedProfileId, true);
        const currentDocument = profile?.documents?.[profileLibraryState.activeDocumentCategory];
        if (!currentDocument) {
            throw new Error('Selected document is unavailable');
        }
        const response = await fetch('/api/identity/profiles/document', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                profile_id: profileLibraryState.selectedProfileId,
                category: profileLibraryState.activeDocumentCategory,
                expected_hash: currentDocument.hash,
                markdown_text: document.getElementById('identity-profile-document-text')?.value || '',
                actor: 'user',
            }),
        });
        const payload = await parseJsonResponse(response);
        if (response.status === 409) {
            profileLibraryState.detailCache.delete(profileLibraryState.selectedProfileId);
            await refreshProfileLibrary(true);
            showNotification('Profile document changed elsewhere. Reloaded latest version.', 'warning');
            await rerenderProfileLibrary();
            return null;
        }
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to save document');
        }
        profileLibraryState.detailCache.delete(profileLibraryState.selectedProfileId);
        await refreshProfileLibrary(true);
        showNotification(`${profileLibraryState.activeDocumentCategory.toUpperCase()} saved`, 'success');
        await rerenderProfileLibrary();
        return payload.document;
    } catch (error) {
        showNotification(`Save failed: ${error.message}`, 'error');
        return null;
    }
}

async function bindSelectedProfileToActiveAgent() {
    const { agentId } = getActiveAgentContext();
    if (!agentId) {
        showNotification('Select an active agent first.', 'warning');
        return null;
    }
    return handleProfileMutation(async () => {
        const response = await fetch('/api/agents/manage', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                action: 'update',
                agent_id: agentId,
                agent: { identity_profile_id: profileLibraryState.selectedProfileId },
            }),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok) {
            throw new Error(payload.error || payload.message || 'Failed to bind profile');
        }
        return payload;
    }, {
        successMessage: `Bound ${profileLibraryState.selectedProfileId} to ${agentId}`,
        errorPrefix: 'Bind failed',
        afterSuccess: async () => {
            profileLibraryState.detailCache.delete(profileLibraryState.selectedProfileId);
            await refreshProfileLibrary(true);
            await window.renderSettingsUI?.();
        },
    });
}

async function pickProfileImportSource() {
    try {
        const response = await fetch('/api/identity/profiles/import/pick-source', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ source_project_path: getValue('identity-import-source-path') || null }),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to pick import source');
        }
        const sourcePathInput = document.getElementById('identity-import-source-path');
        const sourceProfileInput = document.getElementById('identity-import-source-profile');
        if (sourcePathInput) {
            sourcePathInput.value = payload.selected_project_path || '';
        }
        if (sourceProfileInput && !sourceProfileInput.value && Array.isArray(payload.available_profiles) && payload.available_profiles.length) {
            sourceProfileInput.value = payload.available_profiles[0];
        }
        showNotification('Import source selected', 'success');
        return payload;
    } catch (error) {
        showNotification(`Source picker failed: ${error.message}`, 'error');
        return null;
    }
}

async function previewProfileImport() {
    return handleProfileMutation(async () => {
        const response = await fetch('/api/identity/profiles/import/preview', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(readImportRequest()),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to preview import');
        }
        return payload.preview;
    }, {
        successMessage: 'Import preview ready',
        errorPrefix: 'Import preview failed',
        afterSuccess: async (preview) => {
            profileLibraryState.importPreview = preview;
        },
    });
}

async function applyProfileImport() {
    return handleProfileMutation(async () => {
        const request = readImportRequest();
        const response = await fetch('/api/identity/profiles/import/apply', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(request),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to apply import');
        }
        return { payload, request };
    }, {
        successMessage: 'Profile import applied',
        errorPrefix: 'Import apply failed',
        afterSuccess: async ({ payload, request }) => {
            resetProfileLibraryActions();
            profileLibraryState.detailCache.clear();
            setSelectedProfileId(payload.profile?.id || request.target_profile_id);
            await refreshProfileLibrary(true);
            if (payload.binding) {
                await window.renderSettingsUI?.();
            }
            if (payload.binding) {
                showNotification('Profile imported and bound', 'success');
            }
        },
    });
}

export {
    PROFILE_DOCUMENT_CATEGORIES,
    bindSelectedProfileToActiveAgent,
    formatTimestamp,
    getProfileSummary,
    loadProfileDetail,
    loadProfileSummaries,
    pickProfileImportSource,
    previewProfileImport,
    profileLibraryState,
    readImportRequest,
    refreshProfileLibrary,
    rerenderProfileLibrary,
    resetProfileLibraryActions,
    saveSelectedProfileDocument,
    setProfileLibraryRerender,
    setSelectedProfileId,
    submitProfileClone,
    submitProfileCreate,
    applyProfileImport,
};
