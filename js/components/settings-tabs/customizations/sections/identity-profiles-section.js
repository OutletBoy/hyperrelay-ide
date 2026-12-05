import {
    applySelectOptions,
    clearElement,
    createElement,
    createInfoTipNode,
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

function getProfileLibraryContainer() {
    return document.getElementById('customizations-section-content');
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

function formatTimestamp(value) {
    if (!value) {
        return 'Unknown';
    }
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString();
}

function createFieldLabel(text, tipText = '') {
    const label = createElement('label', {
        className: 'text-[11px] uppercase tracking-wide text-gray-400 flex items-center gap-2',
    }, [createElement('span', { text })]);
    if (tipText) {
        label.appendChild(createInfoTipNode(tipText));
    }
    return label;
}

function createInputField({ id, label, placeholder = '', value = '', tipText = '', type = 'text' }) {
    const wrapper = createElement('div', { className: 'space-y-1' });
    wrapper.appendChild(createFieldLabel(label, tipText));
    wrapper.appendChild(createElement('input', {
        id,
        type,
        value,
        placeholder,
        className: 'w-full rounded-lg border border-fuchsia-500/20 bg-[#1b1c20] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-fuchsia-500',
    }));
    return wrapper;
}

function createTextareaField({ id, label, placeholder = '', value = '', rows = 8, tipText = '' }) {
    const wrapper = createElement('div', { className: 'space-y-1' });
    wrapper.appendChild(createFieldLabel(label, tipText));
    wrapper.appendChild(createElement('textarea', {
        id,
        placeholder,
        className: 'w-full rounded-lg border border-fuchsia-500/20 bg-[#111216] px-3 py-3 text-sm text-gray-200 focus:outline-none focus:border-fuchsia-500 resize-y font-mono',
        attrs: { rows: String(rows) },
        text: value,
    }));
    return wrapper;
}

function createActionButton(label, iconClass, onClick, variant = 'secondary') {
    const variants = {
        secondary: 'border border-slate-700 bg-slate-900/70 text-gray-300 hover:border-fuchsia-500/30 hover:text-white',
        primary: 'bg-fuchsia-600 text-white hover:bg-fuchsia-500',
        success: 'bg-emerald-600 text-white hover:bg-emerald-500',
        info: 'border border-cyan-500/30 bg-cyan-600/10 text-cyan-200 hover:bg-cyan-600/20',
        warning: 'border border-amber-500/30 bg-amber-600/10 text-amber-200 hover:bg-amber-600/20',
    };
    return createElement('button', {
        className: `rounded-lg px-3 py-2 text-xs font-semibold transition-colors ${variants[variant] || variants.secondary}`,
        attrs: { type: 'button' },
        on: { click: onClick },
    }, [createElement('i', { className: `fa-solid ${iconClass} mr-2` }), label]);
}

function createChip(text, className) {
    return createElement('span', { className, text });
}

function buildProfileActionToolbar() {
    return createElement('div', { className: 'flex flex-wrap gap-2' }, [
        createActionButton('Create Profile', 'fa-plus', async () => {
            profileLibraryState.actionMode = profileLibraryState.actionMode === 'create' ? '' : 'create';
            profileLibraryState.importPreview = null;
            await rerenderProfileLibrary();
        }),
        createActionButton('Clone Profile', 'fa-copy', async () => {
            profileLibraryState.actionMode = profileLibraryState.actionMode === 'clone' ? '' : 'clone';
            profileLibraryState.importPreview = null;
            await rerenderProfileLibrary();
        }),
        createActionButton('Import From Project', 'fa-file-import', async () => {
            profileLibraryState.actionMode = profileLibraryState.actionMode === 'import' ? '' : 'import';
            await rerenderProfileLibrary();
        }, 'warning'),
    ]);
}

function buildCreateProfilePanel() {
    const panel = createElement('div', {
        className: 'rounded-2xl border border-fuchsia-500/20 bg-slate-950/80 p-4 space-y-4',
    });
    panel.appendChild(createElement('div', { className: 'text-sm font-semibold text-fuchsia-200', text: 'Create Profile' }));
    panel.appendChild(createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-3' }, [
        createInputField({
            id: 'identity-profile-create-id',
            label: 'Profile ID',
            placeholder: 'ux-premium',
            tipText: 'Stable slug used in profile bindings and import targets.',
        }),
        createInputField({
            id: 'identity-profile-create-name',
            label: 'Display Name',
            placeholder: 'UX Premium',
        }),
    ]));
    panel.appendChild(createInputField({
        id: 'identity-profile-create-description',
        label: 'Description',
        placeholder: 'Reusable premium UI profile',
    }));
    panel.appendChild(createElement('div', { className: 'flex justify-end gap-2' }, [
        createActionButton('Cancel', 'fa-xmark', async () => {
            resetProfileLibraryActions();
            await rerenderProfileLibrary();
        }),
        createActionButton('Create Profile', 'fa-plus', submitProfileCreate, 'primary'),
    ]));
    return panel;
}

function buildCloneProfilePanel() {
    const currentProfile = getProfileSummary(profileLibraryState.selectedProfileId);
    const panel = createElement('div', {
        className: 'rounded-2xl border border-fuchsia-500/20 bg-slate-950/80 p-4 space-y-4',
    });
    panel.appendChild(createElement('div', { className: 'text-sm font-semibold text-fuchsia-200', text: 'Clone Profile' }));

    const sourceSelect = createElement('select', {
        id: 'identity-profile-clone-source',
        className: 'w-full rounded-lg border border-fuchsia-500/20 bg-[#1b1c20] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-fuchsia-500',
    });
    applySelectOptions(sourceSelect, profileLibraryState.summaries.map((profile) => ({
        value: profile.id,
        label: `${profile.name} (${profile.id})`,
    })), currentProfile?.id || profileLibraryState.summaries[0]?.id || '');

    panel.appendChild(createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-3' }, [
        createElement('div', { className: 'space-y-1' }, [
            createFieldLabel('Source Profile'),
            sourceSelect,
        ]),
        createInputField({
            id: 'identity-profile-clone-target-id',
            label: 'Target Profile ID',
            placeholder: `${currentProfile?.id || 'profile'}-clone`,
        }),
    ]));
    panel.appendChild(createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-3' }, [
        createInputField({
            id: 'identity-profile-clone-name',
            label: 'Display Name',
            placeholder: `${currentProfile?.name || 'Profile'} Clone`,
        }),
        createInputField({
            id: 'identity-profile-clone-description',
            label: 'Description',
            placeholder: `Cloned from ${currentProfile?.id || ''}`,
        }),
    ]));
    panel.appendChild(createElement('div', { className: 'flex justify-end gap-2' }, [
        createActionButton('Cancel', 'fa-xmark', async () => {
            resetProfileLibraryActions();
            await rerenderProfileLibrary();
        }),
        createActionButton('Clone Profile', 'fa-copy', submitProfileClone, 'primary'),
    ]));
    return panel;
}

function buildImportPreview(preview) {
    const wrapper = createElement('div', {
        className: 'rounded-2xl border border-fuchsia-500/20 bg-black/30 p-4 space-y-4',
    });
    wrapper.appendChild(createElement('div', { className: 'flex flex-wrap items-center gap-2' }, [
        createChip(preview.source_profile_name || preview.source_profile_id || 'Unknown source', 'rounded-full bg-fuchsia-600/20 px-2 py-1 text-[11px] text-fuchsia-200'),
        createElement('span', { className: 'text-gray-500', text: '→' }),
        createChip(preview.target_profile_id || 'Unknown target', 'rounded-full bg-cyan-600/20 px-2 py-1 text-[11px] text-cyan-200'),
        preview.bind_agent_id
            ? createChip(`bind ${preview.bind_agent_id}`, 'rounded-full bg-emerald-600/20 px-2 py-1 text-[11px] text-emerald-200')
            : null,
    ]));

    const warnings = Array.isArray(preview.warnings) ? preview.warnings : [];
    if (warnings.length) {
        wrapper.appendChild(createElement('div', {
            className: 'rounded-xl border border-amber-500/20 bg-amber-600/10 p-3 space-y-1 text-xs text-amber-200',
        }, warnings.map((warning) => createElement('div', {}, [
            createElement('i', { className: 'fa-solid fa-triangle-exclamation mr-2' }),
            warning,
        ]))));
    }

    Object.entries(preview.files || {}).forEach(([category, document]) => {
        const details = createElement('details', {
            className: 'rounded-xl border border-slate-800 bg-slate-950/70 p-3',
        });
        details.appendChild(createElement('summary', {
            className: 'cursor-pointer text-xs font-semibold uppercase tracking-wide text-gray-300',
            text: `${category} — ${document.header?.title || category.toUpperCase()}`,
        }));
        details.appendChild(createElement('div', {
            className: 'mt-3 grid grid-cols-1 xl:grid-cols-2 gap-3',
        }, [
            createElement('div', { className: 'space-y-2' }, [
                createElement('div', { className: 'text-[11px] uppercase tracking-wide text-gray-500', text: 'Imported Markdown' }),
                createElement('pre', {
                    className: 'max-h-64 overflow-auto rounded-lg bg-black/20 p-3 text-xs text-gray-300 whitespace-pre-wrap font-mono',
                    text: document.markdown_text || '',
                }),
            ]),
            createElement('div', { className: 'space-y-2' }, [
                createElement('div', { className: 'text-[11px] uppercase tracking-wide text-gray-500', text: 'Diff Preview' }),
                createElement('pre', {
                    className: 'max-h-64 overflow-auto rounded-lg bg-black/20 p-3 text-xs text-gray-300 whitespace-pre-wrap font-mono',
                    text: (preview.diffs || {})[category] || 'No diff available.',
                }),
            ]),
        ]));
        wrapper.appendChild(details);
    });

    wrapper.appendChild(createElement('div', { className: 'flex justify-end gap-2' }, [
        createActionButton('Close Preview', 'fa-xmark', async () => {
            profileLibraryState.importPreview = null;
            await rerenderProfileLibrary();
        }),
        createActionButton('Apply Import', 'fa-file-import', applyProfileImport, 'success'),
    ]));
    return wrapper;
}

function buildImportProfilePanel() {
    const { agentId } = getActiveAgentContext();
    const panel = createElement('div', {
        className: 'rounded-2xl border border-fuchsia-500/20 bg-slate-950/80 p-4 space-y-4',
    });
    panel.appendChild(createElement('div', { className: 'flex flex-wrap items-start justify-between gap-3' }, [
        createElement('div', { className: 'space-y-1' }, [
            createElement('div', { className: 'text-sm font-semibold text-fuchsia-200', text: 'Import From Project' }),
            createElement('p', {
                className: 'text-xs text-gray-400',
                text: 'Preview-first cross-project import. Imported profiles are copied into the current identity store before any bind occurs.',
            }),
        ]),
        createActionButton('Use Backend Picker', 'fa-folder-open', pickProfileImportSource, 'info'),
    ]));
    panel.appendChild(createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-3' }, [
        createElement('div', { className: 'space-y-1 md:col-span-2' }, [
            createFieldLabel('Source Project Path'),
            createElement('input', {
                id: 'identity-import-source-path',
                type: 'text',
                placeholder: 'C:\\Projects\\AnotherWorkspace',
                className: 'w-full rounded-lg border border-fuchsia-500/20 bg-[#1b1c20] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-fuchsia-500',
            }),
        ]),
        createInputField({ id: 'identity-import-source-profile', label: 'Source Profile ID', placeholder: 'designer-kit' }),
        createElement('div', { className: 'space-y-1' }, [
            createFieldLabel('Import Mode'),
            (() => {
                const select = createElement('select', {
                    id: 'identity-import-target-mode',
                    className: 'w-full rounded-lg border border-fuchsia-500/20 bg-[#1b1c20] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-fuchsia-500',
                });
                applySelectOptions(select, [
                    { value: 'clone_new', label: 'Clone as New Profile' },
                    { value: 'overwrite_existing', label: 'Overwrite Existing Profile' },
                    { value: 'clone_and_bind', label: 'Clone + Bind Current Agent' },
                ], 'clone_new');
                return select;
            })(),
        ]),
        createInputField({ id: 'identity-import-target-profile', label: 'Target Profile ID', placeholder: 'designer-kit-local' }),
        createInputField({ id: 'identity-import-bind-agent', label: 'Bind Agent ID', value: agentId, placeholder: agentId || 'agent-alpha' }),
    ]));
    panel.appendChild(createElement('div', { className: 'flex justify-end gap-2' }, [
        createActionButton('Cancel', 'fa-xmark', async () => {
            resetProfileLibraryActions();
            await rerenderProfileLibrary();
        }),
        createActionButton('Preview Import', 'fa-eye', previewProfileImport, 'primary'),
    ]));
    if (profileLibraryState.importPreview) {
        panel.appendChild(buildImportPreview(profileLibraryState.importPreview));
    }
    return panel;
}

function buildActionPanel() {
    if (profileLibraryState.actionMode === 'create') {
        return buildCreateProfilePanel();
    }
    if (profileLibraryState.actionMode === 'clone') {
        return buildCloneProfilePanel();
    }
    if (profileLibraryState.actionMode === 'import') {
        return buildImportProfilePanel();
    }
    return null;
}

function buildProfileList() {
    const list = createElement('div', { className: 'space-y-2' });
    if (!profileLibraryState.summaries.length) {
        list.appendChild(createElement('div', {
            className: 'rounded-2xl border border-slate-800 bg-slate-950/70 px-4 py-8 text-center text-sm text-gray-500',
            text: 'No profiles found yet.',
        }));
        return list;
    }
    profileLibraryState.summaries.forEach((profile) => {
        const isActive = profile.id === profileLibraryState.selectedProfileId;
        list.appendChild(createElement('button', {
            className: isActive
                ? 'w-full rounded-2xl border border-fuchsia-500/40 bg-fuchsia-600/10 p-3 text-left space-y-2'
                : 'w-full rounded-2xl border border-slate-800 bg-slate-950/70 p-3 text-left space-y-2 hover:border-fuchsia-500/20 transition-colors',
            attrs: { type: 'button' },
            on: {
                click: async () => {
                    setSelectedProfileId(profile.id);
                    profileLibraryState.activeDocumentCategory = 'soul';
                    resetProfileLibraryActions();
                    await rerenderProfileLibrary();
                },
            },
        }, [
            createElement('div', { className: 'flex items-start justify-between gap-3' }, [
                createElement('div', { className: 'min-w-0' }, [
                    createElement('div', { className: 'truncate text-sm font-semibold text-gray-100', text: profile.name || profile.id }),
                    createElement('div', { className: 'truncate font-mono text-[11px] text-gray-500', text: profile.id }),
                ]),
                createChip(`${profile.bound_agent_count || 0} bound`, 'rounded-full bg-slate-900 px-2 py-0.5 text-[10px] text-gray-400'),
            ]),
            createElement('div', { className: 'flex flex-wrap gap-1.5' }, [
                createChip(profile.scope || 'global', 'rounded-full bg-cyan-600/20 px-2 py-0.5 text-[10px] text-cyan-200'),
                createChip(profile.source || 'native', 'rounded-full bg-violet-600/20 px-2 py-0.5 text-[10px] text-violet-200'),
            ]),
            createElement('div', { className: 'text-xs text-gray-400', text: profile.description || 'No description provided.' }),
            createElement('div', { className: 'text-[10px] text-gray-600', text: `Updated ${formatTimestamp(profile.updated_at)}` }),
        ]));
    });
    return list;
}

function buildDocumentTabs(profile) {
    return createElement('div', { className: 'flex flex-wrap gap-2' }, PROFILE_DOCUMENT_CATEGORIES.map((category) => {
        const document = profile.documents?.[category];
        const isActive = category === profileLibraryState.activeDocumentCategory;
        return createElement('button', {
            className: isActive
                ? 'rounded-lg border border-fuchsia-500/50 bg-fuchsia-600/15 px-3 py-2 text-xs font-semibold text-fuchsia-200'
                : 'rounded-lg border border-slate-700 bg-slate-950/70 px-3 py-2 text-xs font-semibold text-gray-300 hover:border-fuchsia-500/30',
            attrs: { type: 'button' },
            on: {
                click: async () => {
                    profileLibraryState.activeDocumentCategory = category;
                    await rerenderProfileLibrary();
                },
            },
        }, [document?.header?.title || category.toUpperCase()] );
    }));
}

function buildBoundAgents(profile) {
    const boundAgentIds = Array.isArray(profile.bound_agent_ids) ? profile.bound_agent_ids : [];
    return createElement('div', {
        className: 'rounded-xl border border-slate-800 bg-slate-950/70 px-3 py-2 text-xs text-gray-400 flex flex-wrap items-center gap-2',
    }, [
        createElement('i', { className: 'fa-solid fa-link text-cyan-300' }),
        createElement('span', { text: `${boundAgentIds.length} bound agent${boundAgentIds.length === 1 ? '' : 's'}` }),
        ...(boundAgentIds.length
            ? boundAgentIds.map((agentId) => createChip(agentId, 'rounded-full bg-cyan-600/10 px-2 py-0.5 text-[10px] text-cyan-200'))
            : [createElement('span', { className: 'text-gray-500', text: 'None' })]),
    ]);
}

function buildProfileDetail(profile) {
    const currentDocument = profile.documents?.[profileLibraryState.activeDocumentCategory] || null;
    const { agentId } = getActiveAgentContext();
    const detail = createElement('div', { className: 'space-y-4' });
    detail.appendChild(createElement('div', { className: 'flex flex-wrap items-start justify-between gap-3' }, [
        createElement('div', { className: 'space-y-2 min-w-0' }, [
            createElement('div', { className: 'flex flex-wrap items-center gap-2' }, [
                createElement('h4', { className: 'text-lg font-bold text-white', text: profile.name || profile.id }),
                createChip(profile.scope || 'global', 'rounded-full bg-cyan-600/20 px-2 py-0.5 text-[10px] text-cyan-200'),
                createChip(profile.source || 'native', 'rounded-full bg-violet-600/20 px-2 py-0.5 text-[10px] text-violet-200'),
            ]),
            createElement('div', { className: 'font-mono text-xs text-gray-500', text: profile.id }),
            createElement('div', { className: 'text-sm text-gray-300', text: profile.description || 'No description provided.' }),
            createElement('div', { className: 'text-xs text-gray-500', text: `Last updated ${formatTimestamp(profile.updated_at)}` }),
        ]),
        createElement('div', { className: 'flex flex-wrap gap-2 justify-end' }, [
            createActionButton(agentId ? 'Bind To Current Agent' : 'No Active Agent', 'fa-link', bindSelectedProfileToActiveAgent, agentId ? 'info' : 'secondary'),
            createActionButton('Clone Selected', 'fa-copy', async () => {
                profileLibraryState.actionMode = 'clone';
                await rerenderProfileLibrary();
            }),
            createActionButton('Import', 'fa-file-import', async () => {
                profileLibraryState.actionMode = 'import';
                await rerenderProfileLibrary();
            }, 'warning'),
        ]),
    ]));
    detail.appendChild(buildBoundAgents(profile));
    detail.appendChild(buildDocumentTabs(profile));
    if (!currentDocument) {
        detail.appendChild(createElement('div', { className: 'text-sm text-gray-500 py-8', text: 'The selected document is unavailable.' }));
        return detail;
    }
    detail.appendChild(createElement('div', {
        className: 'rounded-2xl border border-slate-800 bg-slate-950/70 p-4 space-y-3',
    }, [
        createElement('div', { className: 'flex flex-wrap items-start justify-between gap-3' }, [
            createElement('div', { className: 'space-y-1' }, [
                createElement('div', { className: 'text-sm font-semibold text-gray-100', text: currentDocument.header?.title || profileLibraryState.activeDocumentCategory.toUpperCase() }),
                createElement('div', {
                    className: 'text-xs text-gray-500',
                    text: `Hash ${String(currentDocument.hash || '').slice(0, 8)}... · ${formatTimestamp(currentDocument.header?.last_updated)}`,
                }),
            ]),
            createElement('code', { className: 'text-[10px] text-gray-600', text: currentDocument.path || '' }),
        ]),
        createTextareaField({
            id: 'identity-profile-document-text',
            label: `${profileLibraryState.activeDocumentCategory.toUpperCase()} Markdown`,
            value: currentDocument.markdown_text || '',
            rows: 18,
            tipText: 'Raw markdown is preserved exactly so profile imports and edits remain file-fidelity safe.',
        }),
        createElement('div', { className: 'flex justify-end gap-2' }, [
            createActionButton('Reload Detail', 'fa-rotate', async () => {
                profileLibraryState.detailCache.delete(profile.id);
                await rerenderProfileLibrary();
            }),
            createActionButton(`Save ${profileLibraryState.activeDocumentCategory.toUpperCase()}`, 'fa-save', saveSelectedProfileDocument, 'primary'),
        ]),
    ]));
    return detail;
}

function buildProfileLibraryBody(profile) {
    return createElement('div', {
        className: 'grid grid-cols-1 xl:grid-cols-[320px_minmax(0,1fr)] gap-4',
    }, [
        createElement('div', { className: 'space-y-3' }, [
            createElement('div', { className: 'px-1 text-[11px] uppercase tracking-wide text-gray-500', text: `${profileLibraryState.summaries.length} profiles` }),
            buildProfileList(),
        ]),
        buildProfileDetail(profile),
    ]);
}

async function rerenderProfileLibrary() {
    const container = getProfileLibraryContainer();
    if (container) {
        await renderIdentityProfilesSection(container);
    }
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

async function submitProfileCreate() {
    try {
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
        resetProfileLibraryActions();
        profileLibraryState.detailCache.set(payload.profile.id, payload.profile);
        setSelectedProfileId(payload.profile.id);
        await refreshProfileLibrary(true);
        showNotification('Profile created', 'success');
        await rerenderProfileLibrary();
    } catch (error) {
        showNotification(`Create profile failed: ${error.message}`, 'error');
    }
}

async function submitProfileClone() {
    try {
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
        resetProfileLibraryActions();
        profileLibraryState.detailCache.set(payload.profile.id, payload.profile);
        setSelectedProfileId(payload.profile.id);
        await refreshProfileLibrary(true);
        showNotification('Profile cloned', 'success');
        await rerenderProfileLibrary();
    } catch (error) {
        showNotification(`Clone profile failed: ${error.message}`, 'error');
    }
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
            return;
        }
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to save document');
        }
        profileLibraryState.detailCache.delete(profileLibraryState.selectedProfileId);
        await refreshProfileLibrary(true);
        showNotification(`${profileLibraryState.activeDocumentCategory.toUpperCase()} saved`, 'success');
        await rerenderProfileLibrary();
    } catch (error) {
        showNotification(`Save failed: ${error.message}`, 'error');
    }
}

async function bindSelectedProfileToActiveAgent() {
    const { agentId } = getActiveAgentContext();
    if (!agentId) {
        showNotification('Select an active agent first.', 'warning');
        return;
    }
    try {
        const response = await fetch('/api/agents/manage', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                action: 'update',
                agent_id: agentId,
                agent: {
                    identity_profile_id: profileLibraryState.selectedProfileId,
                },
            }),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok) {
            throw new Error(payload.error || payload.message || 'Failed to bind profile');
        }
        profileLibraryState.detailCache.delete(profileLibraryState.selectedProfileId);
        await refreshProfileLibrary(true);
        showNotification(`Bound ${profileLibraryState.selectedProfileId} to ${agentId}`, 'success');
        await rerenderProfileLibrary();
    } catch (error) {
        showNotification(`Bind failed: ${error.message}`, 'error');
    }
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
    } catch (error) {
        showNotification(`Source picker failed: ${error.message}`, 'error');
    }
}

async function previewProfileImport() {
    try {
        const response = await fetch('/api/identity/profiles/import/preview', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(readImportRequest()),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to preview import');
        }
        profileLibraryState.importPreview = payload.preview;
        showNotification('Import preview ready', 'success');
        await rerenderProfileLibrary();
    } catch (error) {
        showNotification(`Import preview failed: ${error.message}`, 'error');
    }
}

async function applyProfileImport() {
    try {
        const response = await fetch('/api/identity/profiles/import/apply', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(readImportRequest()),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to apply import');
        }
        resetProfileLibraryActions();
        profileLibraryState.detailCache.clear();
        setSelectedProfileId(payload.profile?.id || readImportRequest().target_profile_id);
        await refreshProfileLibrary(true);
        showNotification(payload.binding ? 'Profile imported and bound' : 'Profile imported', 'success');
        await rerenderProfileLibrary();
    } catch (error) {
        showNotification(`Import apply failed: ${error.message}`, 'error');
    }
}

async function renderIdentityProfilesSection(container) {
    clearElement(container);
    container.appendChild(createElement('div', {
        className: 'flex items-center justify-center py-12 text-sm text-gray-400',
    }, [
        createElement('i', { className: 'fa-solid fa-spinner fa-spin mr-2 text-fuchsia-400' }),
        'Loading profile library...',
    ]));
    try {
        await refreshProfileLibrary(false);
        clearElement(container);
        const selectedProfile = await loadProfileDetail(profileLibraryState.selectedProfileId);
        if (!selectedProfile) {
            container.appendChild(createElement('div', {
                className: 'rounded-2xl border border-slate-800 bg-slate-950/70 px-4 py-8 text-center text-sm text-gray-500',
                text: 'No profile is selected.',
            }));
            return;
        }
        container.appendChild(createElement('div', { className: 'space-y-4' }, [
            createElement('div', { className: 'flex flex-wrap items-start justify-between gap-3' }, [
                createElement('div', { className: 'space-y-1' }, [
                    createElement('div', { className: 'flex items-center gap-2 flex-wrap' }, [
                        createElement('h4', { className: 'text-sm font-bold text-fuchsia-300', text: 'Profile Library' }),
                        createChip('Identity', 'rounded-full bg-fuchsia-600/20 px-2 py-0.5 text-[10px] text-fuchsia-200'),
                    ]),
                    createElement('p', {
                        className: 'text-xs text-gray-400',
                        text: 'Create, clone, import, and edit reusable profile bundles, then bind them to agents by profile ID.',
                    }),
                ]),
                buildProfileActionToolbar(),
            ]),
            buildActionPanel(),
            buildProfileLibraryBody(selectedProfile),
        ].filter(Boolean)));
    } catch (error) {
        clearElement(container);
        container.appendChild(createElement('div', {
            className: 'rounded-2xl border border-red-500/20 bg-red-600/10 px-4 py-6 text-sm text-red-300',
        }, [
            createElement('i', { className: 'fa-solid fa-triangle-exclamation mr-2' }),
            `Failed to load profile library: ${error.message}`,
        ]));
    }
}

export {
    renderIdentityProfilesSection,
};
