import {
    clearElement,
    createElement,
    createInfoTipNode,
    ensureCustomizationsLoaded,
    ensureInfoTipDelegation,
} from './customizations-shared.js';
import {
    getCustomizationSection,
    getCustomizationSectionGroups,
    normalizeCustomizationSectionId,
} from './customizations-registry.js';

const SECTION_TONE_CLASSES = {
    amber: 'bg-amber-600/20 text-amber-200',
    cyan: 'bg-cyan-600/20 text-cyan-200',
    orange: 'bg-orange-600/20 text-orange-200',
    purple: 'bg-purple-600/20 text-purple-200',
    emerald: 'bg-emerald-600/20 text-emerald-200',
    blue: 'bg-blue-600/20 text-blue-200',
    indigo: 'bg-indigo-600/20 text-indigo-200',
    lime: 'bg-lime-600/20 text-lime-200',
    fuchsia: 'bg-fuchsia-600/20 text-fuchsia-200',
    pink: 'bg-pink-600/20 text-pink-200',
    violet: 'bg-violet-600/20 text-violet-200',
    rose: 'bg-rose-600/20 text-rose-200',
    red: 'bg-red-600/20 text-red-200',
    teal: 'bg-teal-600/20 text-teal-200',
};

function getSectionToneClasses(tone) {
    return SECTION_TONE_CLASSES[tone] || 'bg-slate-800 text-gray-300';
}

function getActiveCustomizationsSectionId() {
    return normalizeCustomizationSectionId(window.activeCustomizationsTab);
}

function setActiveCustomizationsSectionId(sectionId) {
    window.activeCustomizationsTab = normalizeCustomizationSectionId(sectionId);
    return window.activeCustomizationsTab;
}

function buildStorageMeta() {
    const items = [];
    if (window.customizationsStoragePath) {
        items.push(createElement('span', { className: 'flex items-center gap-1' }, [
            createElement('i', { className: 'fa-solid fa-hard-drive text-gray-500' }),
            createElement('code', {
                className: 'bg-black/20 px-1.5 py-0.5 rounded text-[10px] text-gray-400',
                text: window.customizationsStoragePath,
            }),
        ]));
    }
    if (window.customizationsVersion) {
        items.push(createElement('span', {
            className: 'text-[10px] px-1.5 py-0.5 rounded bg-slate-900/70 text-gray-500',
            text: `v${window.customizationsVersion}`,
        }));
    }
    return createElement('div', {
        className: 'flex flex-wrap items-center gap-2 text-[10px] text-gray-500',
    }, items);
}

function buildSectionButton(section, activeSectionId) {
    const isActive = section.id === activeSectionId;
    const toneClasses = getSectionToneClasses(section.tone);
    const className = isActive
        ? 'w-full text-left rounded-xl px-3 py-2.5 border border-fuchsia-500/50 bg-fuchsia-600/15 text-fuchsia-100 shadow-[0_0_0_1px_rgba(217,70,239,0.08)]'
        : 'w-full text-left rounded-xl px-3 py-2.5 border border-slate-800 bg-slate-900/50 text-gray-300 hover:border-fuchsia-500/30 hover:bg-slate-900/80 transition-colors';
    return createElement('button', {
        className,
        attrs: { type: 'button' },
        on: {
            click: () => {
                window.switchCustomizationsTab?.(section.id);
            },
        },
    }, [
        createElement('div', { className: 'flex items-center justify-between gap-3' }, [
            createElement('div', { className: 'flex items-center gap-2 min-w-0' }, [
                createElement('i', { className: `fa-solid ${section.icon} text-xs shrink-0` }),
                createElement('span', { className: 'text-sm font-semibold truncate', text: section.label }),
            ]),
            createElement('span', {
                className: `text-[10px] px-2 py-0.5 rounded-full shrink-0 ${toneClasses}`,
                text: section.group,
            }),
        ]),
        createElement('div', {
            className: 'mt-1 text-[11px] leading-4 text-gray-500',
            text: section.description,
        }),
    ]);
}

function buildNavigationRail(activeSectionId) {
    const rail = createElement('aside', {
        className: 'xl:sticky xl:top-0 self-start space-y-4 rounded-2xl border border-slate-800 bg-[#101014] p-4',
    });
    rail.appendChild(createElement('div', { className: 'space-y-1' }, [
        createElement('div', { className: 'flex items-center gap-2' }, [
            createElement('h3', { className: 'text-sm font-bold text-fuchsia-200', text: 'Premium Customizations' }),
            createElement('span', {
                className: 'text-[10px] px-2 py-0.5 rounded-full bg-fuchsia-600/20 text-fuchsia-200',
                text: 'Modular',
            }),
        ]),
        createElement('p', {
            className: 'text-xs text-gray-400',
            text: 'Project instructions, knowledge, identity, and runtime controls are now grouped by domain.',
        }),
    ]));
    rail.appendChild(buildStorageMeta());
    getCustomizationSectionGroups().forEach((group) => {
        const block = createElement('div', { className: 'space-y-2' });
        block.appendChild(createElement('div', {
            className: 'text-[11px] uppercase tracking-[0.18em] text-gray-500 px-1',
            text: group.label,
        }));
        group.sections.forEach((section) => {
            block.appendChild(buildSectionButton(section, activeSectionId));
        });
        rail.appendChild(block);
    });
    return rail;
}

function buildSectionHeader(section) {
    const toneClasses = getSectionToneClasses(section.tone);
    return createElement('div', {
        className: 'rounded-2xl border border-slate-800 bg-slate-950/70 p-5 space-y-3',
    }, [
        createElement('div', { className: 'flex flex-wrap items-center gap-2' }, [
            createElement('h3', { className: 'text-lg font-bold text-white', text: section.label }),
            createElement('span', {
                className: `text-[10px] px-2 py-0.5 rounded-full ${toneClasses}`,
                text: section.group,
            }),
            createInfoTipNode(section.description),
        ]),
        createElement('p', {
            className: 'text-sm text-gray-400',
            text: section.description,
        }),
    ]);
}

async function renderActiveCustomizationSection(contentHost) {
    const section = getCustomizationSection(getActiveCustomizationsSectionId());
    if (!section) {
        clearElement(contentHost);
        contentHost.appendChild(createElement('div', {
            className: 'text-sm text-gray-500 py-8 text-center',
            text: 'Unknown customizations section.',
        }));
        return;
    }
    clearElement(contentHost);
    contentHost.appendChild(buildSectionHeader(section));
    const body = createElement('section', {
        id: 'customizations-section-content',
        className: 'rounded-2xl border border-slate-800 bg-[#111216] p-5 min-h-[420px]',
    });
    contentHost.appendChild(body);
    await Promise.resolve(section.render(body));
}

async function renderCustomizationsShell(container) {
    ensureInfoTipDelegation();
    clearElement(container);
    const ready = await ensureCustomizationsLoaded();
    if (!ready) {
        container.appendChild(createElement('div', {
            className: 'text-red-400 text-sm py-10 text-center',
            text: 'Failed to load customizations.',
        }));
        return;
    }
    const activeSectionId = setActiveCustomizationsSectionId(getActiveCustomizationsSectionId());
    const layout = createElement('div', {
        className: 'grid grid-cols-1 xl:grid-cols-[320px_minmax(0,1fr)] gap-4',
    });
    const contentHost = createElement('div', {
        id: 'customizations-shell-content',
        className: 'space-y-4 min-w-0',
    });
    layout.appendChild(buildNavigationRail(activeSectionId));
    layout.appendChild(contentHost);
    container.appendChild(layout);
    await renderActiveCustomizationSection(contentHost);
}

async function renderCustomizationsTab() {
    const container = document.getElementById('settings-tab-content');
    if (!container) {
        return;
    }
    clearElement(container);
    container.appendChild(createElement('div', {
        className: 'flex items-center justify-center py-12 text-sm text-gray-400',
    }, [
        createElement('i', { className: 'fa-solid fa-spinner fa-spin mr-2 text-fuchsia-400' }),
        'Loading customizations...',
    ]));
    await renderCustomizationsShell(container);
}

async function switchCustomizationsTab(sectionId) {
    setActiveCustomizationsSectionId(sectionId);
    await renderCustomizationsTab();
}

async function renderCustomizationsContent() {
    const contentHost = document.getElementById('customizations-shell-content');
    if (!contentHost) {
        await renderCustomizationsTab();
        return;
    }
    await renderActiveCustomizationSection(contentHost);
}

window.renderCustomizationsShell = renderCustomizationsShell;
window.renderCustomizationsTab = renderCustomizationsTab;
window.renderCustomizationsContent = renderCustomizationsContent;
window.switchCustomizationsTab = switchCustomizationsTab;

export {
    getActiveCustomizationsSectionId,
    renderCustomizationsContent,
    renderCustomizationsShell,
    renderCustomizationsTab,
    setActiveCustomizationsSectionId,
    switchCustomizationsTab,
};
