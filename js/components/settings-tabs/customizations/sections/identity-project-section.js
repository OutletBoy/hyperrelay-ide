import {
    clearElement,
    createElement,
    parseJsonResponse,
    showNotification,
} from '../customizations-shared.js';
import {
    createActionButton,
    createChip,
    createInputField,
    createTextareaField,
} from '../customizations-ui-kit.js';

let _projectIdentityPayload = null;
let _projectIdentityLoading = false;

async function loadProjectIdentity(force = false) {
    if (_projectIdentityPayload && !force) {
        return _projectIdentityPayload;
    }
    const response = await fetch('/api/identity/project');
    const payload = await parseJsonResponse(response);
    if (!response.ok || payload.ok === false) {
        throw new Error(payload.message || payload.error || 'Failed to load project identity');
    }
    _projectIdentityPayload = payload;
    return payload;
}

function getProjectIdentityContainer() {
    return document.getElementById('customizations-section-content');
}

function readProjectFormValue(id) {
    return String(document.getElementById(id)?.value || '').trim();
}

function buildProjectIdentityMeta(payload) {
    return createElement('div', { className: 'flex flex-wrap items-center gap-2 text-[10px] text-gray-500' }, [
        createElement('span', { className: 'flex items-center gap-1' }, [
            createElement('i', { className: 'fa-solid fa-hard-drive text-gray-500' }),
            createElement('code', {
                className: 'rounded bg-black/20 px-1.5 py-0.5 text-gray-400',
                text: payload.storage_path || '',
            }),
        ]),
        createChip(`hash ${String(payload.hash || '').slice(0, 8)}...`, 'rounded-full bg-slate-900 px-2 py-0.5 text-[10px] text-gray-400'),
        createChip('PROJECT.md', 'rounded-full bg-cyan-600/20 px-2 py-0.5 text-[10px] text-cyan-200'),
    ]);
}

function buildProjectIdentityForm(payload) {
    const project = payload.project || {};
    const frameworks = Array.isArray(project.frameworks) ? project.frameworks.join(', ') : '';
    const facts = Array.isArray(project.facts) ? project.facts.join('\n') : '';

    return createElement('div', { className: 'space-y-4' }, [
        createElement('div', { className: 'flex flex-wrap items-start justify-between gap-3' }, [
            createElement('div', { className: 'space-y-1' }, [
                createElement('div', { className: 'flex items-center gap-2 flex-wrap' }, [
                    createElement('h4', { className: 'text-sm font-bold text-cyan-300', text: 'Project Identity' }),
                    createChip('Identity', 'rounded-full bg-cyan-600/20 px-2 py-0.5 text-[10px] text-cyan-200'),
                ]),
                createElement('p', {
                    className: 'text-xs text-gray-400',
                    text: 'Structured workspace identity surfaced from the verified /api/identity/project bridge and synced back into the legacy soul contract.',
                }),
            ]),
            createActionButton('Reload', 'fa-rotate', reloadIdentityProjectSection, 'secondary'),
        ]),
        buildProjectIdentityMeta(payload),
        createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-4' }, [
            createInputField({
                id: 'identity-project-name',
                label: 'Name',
                value: project.name || '',
                tipText: 'The canonical project name recorded in PROJECT.md and mirrored into the legacy soul bridge.',
                className: 'w-full rounded-lg border border-cyan-500/20 bg-[#1b1c20] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-cyan-500',
            }),
            createInputField({
                id: 'identity-project-type',
                label: 'Type',
                value: project.type || '',
                className: 'w-full rounded-lg border border-cyan-500/20 bg-[#1b1c20] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-cyan-500',
            }),
            createInputField({
                id: 'identity-project-language',
                label: 'Primary Language',
                value: project.primary_language || '',
                className: 'w-full rounded-lg border border-cyan-500/20 bg-[#1b1c20] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-cyan-500',
            }),
            createInputField({
                id: 'identity-project-frameworks',
                label: 'Frameworks',
                value: frameworks,
                placeholder: 'Flask, Electron, SQLite',
                className: 'w-full rounded-lg border border-cyan-500/20 bg-[#1b1c20] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-cyan-500',
            }),
        ]),
        createTextareaField({
            id: 'identity-project-facts',
            label: 'Facts',
            value: facts,
            rows: 8,
            tipText: 'One fact per line. These are durable project truths that should survive chat refreshes and inform agent decisions.',
            className: 'w-full rounded-lg border border-cyan-500/20 bg-[#111216] px-3 py-3 text-sm text-gray-200 focus:outline-none focus:border-cyan-500 resize-y font-mono',
        }),
        createElement('details', {
            className: 'rounded-xl border border-slate-800 bg-slate-950/70 p-3',
        }, [
            createElement('summary', {
                className: 'cursor-pointer text-xs font-semibold uppercase tracking-wide text-gray-300',
                text: 'Raw Markdown Source',
            }),
            createElement('pre', {
                className: 'mt-3 whitespace-pre-wrap rounded-lg bg-black/20 p-3 text-xs text-gray-400 font-mono',
                text: payload.markdown_text || '',
            }),
        ]),
        createElement('div', { className: 'flex justify-end gap-2' }, [
            createActionButton('Save Project Identity', 'fa-save', saveIdentityProjectSection, 'primary'),
        ]),
    ]);
}

async function renderIdentityProjectSection(container = getProjectIdentityContainer(), force = false) {
    if (!container || _projectIdentityLoading) {
        return;
    }
    _projectIdentityLoading = true;
    clearElement(container);
    container.appendChild(createElement('div', {
        className: 'flex items-center justify-center py-12 text-sm text-gray-400',
    }, [
        createElement('i', { className: 'fa-solid fa-spinner fa-spin mr-2 text-cyan-400' }),
        'Loading project identity...',
    ]));
    try {
        const payload = await loadProjectIdentity(force);
        clearElement(container);
        container.appendChild(buildProjectIdentityForm(payload));
    } catch (error) {
        clearElement(container);
        container.appendChild(createElement('div', {
            className: 'rounded-2xl border border-red-500/20 bg-red-600/10 px-4 py-6 text-sm text-red-300',
        }, [
            createElement('i', { className: 'fa-solid fa-triangle-exclamation mr-2' }),
            `Failed to load project identity: ${error.message}`,
        ]));
    } finally {
        _projectIdentityLoading = false;
    }
}

async function reloadIdentityProjectSection() {
    _projectIdentityPayload = null;
    await renderIdentityProjectSection(getProjectIdentityContainer(), true);
}

async function saveIdentityProjectSection() {
    try {
        const frameworks = readProjectFormValue('identity-project-frameworks')
            .split(',')
            .map((item) => item.trim())
            .filter(Boolean);
        const facts = readProjectFormValue('identity-project-facts')
            .split(/\r?\n/)
            .map((item) => item.trim())
            .filter(Boolean);
        const response = await fetch('/api/identity/project', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                actor: 'user',
                expected_hash: _projectIdentityPayload?.hash || null,
                project: {
                    name: readProjectFormValue('identity-project-name'),
                    type: readProjectFormValue('identity-project-type'),
                    primary_language: readProjectFormValue('identity-project-language'),
                    frameworks,
                    facts,
                },
            }),
        });
        const payload = await parseJsonResponse(response);
        if (response.status === 409) {
            showNotification('Project identity changed elsewhere. Reloading...', 'warning');
            await reloadIdentityProjectSection();
            return;
        }
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to save project identity');
        }
        _projectIdentityPayload = payload;
        showNotification('Project identity saved', 'success');
        await renderIdentityProjectSection(getProjectIdentityContainer(), true);
    } catch (error) {
        showNotification(`Project identity save failed: ${error.message}`, 'error');
    }
}

window.reloadIdentityProjectSection = reloadIdentityProjectSection;
window.saveIdentityProjectSection = saveIdentityProjectSection;

export {
    reloadIdentityProjectSection,
    renderIdentityProjectSection,
    saveIdentityProjectSection,
};
