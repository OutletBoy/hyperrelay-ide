import {
    applySelectOptions,
    clearElement,
    createElement,
    getActiveAgentContext,
} from '../customizations-shared.js';
import {
    createActionButton,
    createChip,
    createFieldLabel,
    createInputField,
    createTextareaField,
} from '../customizations-ui-kit.js';
import {
    PROFILE_DOCUMENT_CATEGORIES,
    applyProfileImport,
    bindSelectedProfileToActiveAgent,
    formatTimestamp,
    getProfileSummary,
    loadProfileDetail,
    pickProfileImportSource,
    previewProfileImport,
    profileLibraryState,
    refreshProfileLibrary,
    rerenderProfileLibrary,
    resetProfileLibraryActions,
    saveSelectedProfileDocument,
    setProfileLibraryRerender,
    setSelectedProfileId,
    submitProfileClone,
    submitProfileCreate,
} from './identity-profiles-store.js';

function buildActionToolbar() {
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

function buildCreatePanel() {
    return createElement('div', {
        className: 'rounded-2xl border border-fuchsia-500/20 bg-slate-950/80 p-4 space-y-4',
    }, [
        createElement('div', { className: 'text-sm font-semibold text-fuchsia-200', text: 'Create Profile' }),
        createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-3' }, [
            createInputField({
                id: 'identity-profile-create-id',
                label: 'Profile ID',
                placeholder: 'ux-premium',
                tipText: 'Stable slug used by bindings, imports, and profile references.',
            }),
            createInputField({
                id: 'identity-profile-create-name',
                label: 'Display Name',
                placeholder: 'UX Premium',
            }),
        ]),
        createInputField({
            id: 'identity-profile-create-description',
            label: 'Description',
            placeholder: 'Reusable premium UI profile',
        }),
        createElement('div', { className: 'flex justify-end gap-2' }, [
            createActionButton('Cancel', 'fa-xmark', async () => {
                resetProfileLibraryActions();
                await rerenderProfileLibrary();
            }),
            createActionButton('Create Profile', 'fa-plus', submitProfileCreate, 'primary'),
        ]),
    ]);
}

function buildClonePanel() {
    const currentProfile = getProfileSummary(profileLibraryState.selectedProfileId);
    const sourceSelect = createElement('select', {
        id: 'identity-profile-clone-source',
        className: 'w-full rounded-lg border border-fuchsia-500/20 bg-[#1b1c20] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-fuchsia-500',
    });
    applySelectOptions(sourceSelect, profileLibraryState.summaries.map((profile) => ({
        value: profile.id,
        label: `${profile.name} (${profile.id})`,
    })), currentProfile?.id || profileLibraryState.summaries[0]?.id || '');
    return createElement('div', {
        className: 'rounded-2xl border border-fuchsia-500/20 bg-slate-950/80 p-4 space-y-4',
    }, [
        createElement('div', { className: 'text-sm font-semibold text-fuchsia-200', text: 'Clone Profile' }),
        createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-3' }, [
            createElement('div', { className: 'space-y-1' }, [
                createFieldLabel('Source Profile'),
                sourceSelect,
            ]),
            createInputField({
                id: 'identity-profile-clone-target-id',
                label: 'Target Profile ID',
                placeholder: `${currentProfile?.id || 'profile'}-clone`,
            }),
        ]),
        createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-3' }, [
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
        ]),
        createElement('div', { className: 'flex justify-end gap-2' }, [
            createActionButton('Cancel', 'fa-xmark', async () => {
                resetProfileLibraryActions();
                await rerenderProfileLibrary();
            }),
            createActionButton('Clone Profile', 'fa-copy', submitProfileClone, 'primary'),
        ]),
    ]);
}

function buildImportPreview(preview) {
    const warnings = Array.isArray(preview.warnings) ? preview.warnings : [];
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

function buildImportPanel() {
    const { agentId } = getActiveAgentContext();
    const modeSelect = createElement('select', {
        id: 'identity-import-target-mode',
        className: 'w-full rounded-lg border border-fuchsia-500/20 bg-[#1b1c20] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-fuchsia-500',
    });
    applySelectOptions(modeSelect, [
        { value: 'clone_new', label: 'Clone as New Profile' },
        { value: 'overwrite_existing', label: 'Overwrite Existing Profile' },
        { value: 'clone_and_bind', label: 'Clone + Bind Current Agent' },
    ], 'clone_new');
    const panel = createElement('div', {
        className: 'rounded-2xl border border-fuchsia-500/20 bg-slate-950/80 p-4 space-y-4',
    });
    panel.appendChild(createElement('div', { className: 'flex flex-wrap items-start justify-between gap-3' }, [
        createElement('div', { className: 'space-y-1' }, [
            createElement('div', { className: 'text-sm font-semibold text-fuchsia-200', text: 'Import From Project' }),
            createElement('p', {
                className: 'text-xs text-gray-400',
                text: 'Preview-first cross-project import. Imported profiles are copied into the current identity store before any binding occurs.',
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
        createElement('div', { className: 'space-y-1' }, [createFieldLabel('Import Mode'), modeSelect]),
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
        return buildCreatePanel();
    }
    if (profileLibraryState.actionMode === 'clone') {
        return buildClonePanel();
    }
    if (profileLibraryState.actionMode === 'import') {
        return buildImportPanel();
    }
    return null;
}

function buildProfileList() {
    if (!profileLibraryState.summaries.length) {
        return createElement('div', {
            className: 'rounded-2xl border border-slate-800 bg-slate-950/70 px-4 py-8 text-center text-sm text-gray-500',
            text: 'No profiles found yet.',
        });
    }
    return createElement('div', { className: 'space-y-2' }, profileLibraryState.summaries.map((profile) => {
        const isActive = profile.id === profileLibraryState.selectedProfileId;
        return createElement('button', {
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
        ]);
    }));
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
        }, [document?.header?.title || category.toUpperCase()]);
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
    const currentDocument = profile.documents?.[profileLibraryState.activeDocumentCategory];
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
            createActionButton(agentId ? 'Bind To Current Agent' : 'No Active Agent', 'fa-link', bindSelectedProfileToActiveAgent, agentId ? 'info' : 'secondary', !agentId),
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
                await refreshProfileLibrary(true);
                await rerenderProfileLibrary();
            }),
            createActionButton(`Save ${profileLibraryState.activeDocumentCategory.toUpperCase()}`, 'fa-save', saveSelectedProfileDocument, 'primary'),
        ]),
    ]));
    return detail;
}

function buildLayout(profile) {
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

async function renderIdentityProfilesSection(container) {
    setProfileLibraryRerender(async () => {
        const host = document.getElementById('customizations-section-content');
        if (host) {
            await renderIdentityProfilesSection(host);
        }
    });
    clearElement(container);
    container.appendChild(createElement('div', {
        className: 'flex items-center justify-center py-12 text-sm text-gray-400',
    }, [
        createElement('i', { className: 'fa-solid fa-spinner fa-spin mr-2 text-fuchsia-400' }),
        'Loading profile library...',
    ]));
    try {
        await refreshProfileLibrary(false);
        const selectedProfile = await loadProfileDetail(profileLibraryState.selectedProfileId);
        clearElement(container);
        if (!selectedProfile) {
            container.appendChild(createElement('div', {
                className: 'rounded-2xl border border-slate-800 bg-slate-950/70 px-4 py-8 text-center text-sm text-gray-500',
                text: 'No profile is selected.',
            }));
            return;
        }
        const actionPanel = buildActionPanel();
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
                buildActionToolbar(),
            ]),
            actionPanel,
            buildLayout(selectedProfile),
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
