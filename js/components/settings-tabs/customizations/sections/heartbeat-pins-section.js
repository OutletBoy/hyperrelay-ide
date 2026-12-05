import {
    clearElement,
    createElement,
    createInfoTipNode,
    getActiveAgentContext,
    showNotification,
} from '../customizations-shared.js';
import {
    archiveHeartbeatPin,
    buildHeartbeatPinSourceIndex,
    getHeartbeatPinSourceKey,
    listHeartbeatPins,
    sortPinsForDisplay,
    updateHeartbeatPin,
} from './heartbeat-pins-store.js';

const SECTION_STATE = {
    includeArchived: false,
};

function getHeartbeatPinsContainer() {
    return document.getElementById('customizations-section-content');
}

function getHeartbeatPinManagerFilter() {
    return window.HeartbeatPinUI?.getManagerFilter?.() || null;
}

function pinMatchesManagerFilter(pin, filter) {
    if (!filter) {
        return true;
    }
    if (Array.isArray(filter.pinIds) && filter.pinIds.length) {
        return filter.pinIds.includes(String(pin?.pin_id || '').trim());
    }
    return String(pin?.source_chat_file || '').trim() === String(filter.chatFile || '').trim()
        && String(pin?.source_message_id || '').trim() === String(filter.messageId || '').trim();
}

function getPinSourceState(pin, sourceIndex) {
    const sourceKey = getHeartbeatPinSourceKey(pin?.source_chat_file, pin?.source_message_id);
    return sourceIndex?.[sourceKey] || {
        chat_file: String(pin?.source_chat_file || 'default.json'),
        message_id: String(pin?.source_message_id || '').trim(),
        exists: false,
        error: '',
    };
}

function createStatusChip(text, className) {
    return createElement('span', {
        className: `text-[10px] px-2 py-0.5 rounded-full ${className}`,
        text,
    });
}

function createActionButton(label, iconClass, onClick, variant = 'secondary', disabled = false) {
    const variants = {
        secondary: 'border border-slate-700 bg-slate-900/70 text-gray-300 hover:border-fuchsia-500/30 hover:text-white',
        primary: 'bg-fuchsia-600 text-white hover:bg-fuchsia-500',
        danger: 'bg-red-600 text-white hover:bg-red-500',
    };
    return createElement('button', {
        className: `rounded-lg px-3 py-2 text-xs font-semibold transition-colors ${variants[variant] || variants.secondary} ${disabled ? 'opacity-50 cursor-not-allowed' : ''}`,
        attrs: { type: 'button', ...(disabled ? { disabled: 'disabled' } : {}) },
        on: disabled ? {} : {
            click: async () => {
                try {
                    await onClick();
                } catch (error) {
                    showNotification(error?.message || 'Heartbeat pin action failed', 'error');
                }
            },
        },
    }, [createElement('i', { className: `fa-solid ${iconClass} mr-2` }), label]);
}

function buildPinsToolbar({ onRefresh, activeFilter, visibleCount, totalCount }) {
    const { chatFile } = getActiveAgentContext();
    return createElement('div', {
        className: 'rounded-2xl border border-slate-800 bg-slate-950/80 p-4 space-y-4',
    }, [
        createElement('div', { className: 'flex flex-wrap items-start justify-between gap-3' }, [
            createElement('div', { className: 'space-y-1' }, [
                createElement('div', { className: 'flex items-center gap-2 flex-wrap' }, [
                    createElement('h4', { className: 'text-sm font-bold text-rose-300', text: 'Heartbeat Pins' }),
                    createStatusChip('Managed Store', 'bg-rose-600/20 text-rose-200'),
                    createInfoTipNode('Pins are persistent standing instructions compiled into Heartbeat planner beats for the active chat or the whole workspace.'),
                ]),
                createElement('p', {
                    className: 'text-xs text-gray-400',
                    text: activeFilter
                        ? `Showing source-linked pins for ${activeFilter.chatFile} · ${activeFilter.messageId}.`
                        : `Pins shown here include workspace-wide entries plus chat-scoped pins for ${chatFile}.`,
                }),
            ]),
            createElement('div', { className: 'flex flex-wrap gap-2 items-center' }, [
                createElement('label', { className: 'flex items-center gap-2 text-xs text-gray-400 rounded-lg border border-slate-800 bg-black/20 px-3 py-2' }, [
                    createElement('input', {
                        type: 'checkbox',
                        checked: SECTION_STATE.includeArchived,
                        className: 'h-4 w-4 rounded border-gray-600 bg-slate-700 text-rose-500 focus:ring-rose-500/30',
                        on: {
                            change: async (event) => {
                                SECTION_STATE.includeArchived = !!event.target.checked;
                                await onRefresh();
                            },
                        },
                    }),
                    createElement('span', { text: 'Show archived' }),
                ]),
                createActionButton('Refresh', 'fa-rotate', onRefresh),
            ]),
        ]),
        activeFilter ? createElement('div', {
            className: 'flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/20 bg-amber-600/10 px-3 py-3',
        }, [
            createElement('div', { className: 'space-y-1' }, [
                createElement('div', { className: 'text-xs font-semibold text-amber-200', text: 'Source message filter active' }),
                createElement('div', {
                    className: 'text-[11px] text-amber-100/80',
                    text: `${visibleCount} of ${totalCount} pins originate from ${activeFilter.chatFile} · ${activeFilter.messageId}.`,
                }),
            ]),
            createActionButton('Show All Pins', 'fa-list', async () => {
                window.HeartbeatPinUI?.setManagerFilter?.(null);
                await onRefresh();
            }),
        ]) : null,
    ]);
}

function buildEmptyState(activeFilter = null) {
    return createElement('div', {
        className: 'rounded-2xl border border-dashed border-slate-800 bg-black/20 px-4 py-10 text-center space-y-2',
    }, [
        createElement('div', {
            className: 'text-sm font-semibold text-gray-200',
            text: activeFilter ? 'No Heartbeat pins match this source message' : 'No Heartbeat pins yet',
        }),
        createElement('p', {
            className: 'text-xs text-gray-500 max-w-xl mx-auto',
            text: activeFilter
                ? 'Try clearing the source filter to browse every managed Heartbeat instruction for this chat and workspace.'
                : 'Use the 📌 action on a chat message to extract a reusable standing instruction for Heartbeat.',
        }),
    ]);
}

function buildPinCard(pin, sourceIndex, onRefresh) {
    const sourceState = getPinSourceState(pin, sourceIndex);
    const sourceAvailable = !!sourceState.message_id && !!sourceState.exists;
    const sourceUnavailable = !!sourceState.message_id && !sourceAvailable;
    const scopeSelect = createElement('select', {
        className: 'rounded-lg border border-slate-700 bg-[#111216] px-3 py-2 text-xs text-gray-200 focus:outline-none focus:border-rose-500',
    }, [
        createElement('option', { value: 'chat', text: 'Chat only', attrs: pin.scope === 'chat' ? { selected: 'selected' } : {} }),
        createElement('option', { value: 'workspace', text: 'Workspace', attrs: pin.scope === 'workspace' ? { selected: 'selected' } : {} }),
    ]);
    const enabledToggle = createElement('input', {
        type: 'checkbox',
        checked: !!pin.enabled,
        className: 'h-4 w-4 rounded border-gray-600 bg-slate-700 text-rose-500 focus:ring-rose-500/30',
    });
    const labelInput = createElement('input', {
        type: 'text',
        value: String(pin.label || ''),
        className: 'w-full rounded-lg border border-slate-700 bg-[#111216] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-rose-500',
        attrs: { maxlength: '80' },
    });
    const instructionInput = createElement('textarea', {
        value: String(pin.instruction_text || ''),
        className: 'w-full min-h-[110px] rounded-lg border border-slate-700 bg-[#111216] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-rose-500 resize-y',
        attrs: { maxlength: '1000' },
    });
    const metadataRow = createElement('div', { className: 'flex flex-wrap items-center gap-2' }, [
        createStatusChip(pin.scope === 'workspace' ? 'Workspace' : 'Chat', 'bg-fuchsia-600/20 text-fuchsia-200'),
        createStatusChip(pin.enabled ? 'Enabled' : 'Disabled', pin.enabled ? 'bg-emerald-600/20 text-emerald-200' : 'bg-slate-800 text-gray-300'),
        pin.archived_at ? createStatusChip('Archived', 'bg-red-600/20 text-red-200') : null,
        createStatusChip(`Source ${pin.source_chat_file || 'default.json'}`, 'bg-slate-800 text-gray-300'),
        sourceAvailable ? createStatusChip('Source linked', 'bg-sky-600/20 text-sky-200') : null,
        sourceUnavailable ? createStatusChip(sourceState.error ? 'Source lookup failed' : 'Source missing', 'bg-amber-600/20 text-amber-200') : null,
    ]);
    const sourceText = [pin.source_role || 'message', pin.source_message_id || ''].filter(Boolean).join(' · ');
    const card = createElement('div', {
        className: 'rounded-2xl border border-slate-800 bg-slate-950/80 p-4 space-y-4',
    }, [
        createElement('div', { className: 'flex flex-wrap items-start justify-between gap-3' }, [
            createElement('div', { className: 'space-y-2 min-w-0 flex-1' }, [
                metadataRow,
                createElement('div', { className: 'text-xs text-gray-500', text: sourceText || 'Pinned from chat history' }),
                sourceUnavailable ? createElement('div', {
                    className: 'rounded-xl border border-amber-500/20 bg-amber-600/10 px-3 py-2 text-xs text-amber-100/90',
                    text: sourceState.error
                        ? `Source lookup failed: ${sourceState.error}`
                        : `Source message ${sourceState.message_id} is no longer present in ${sourceState.chat_file}. The pin remains active until archived or edited.`,
                }) : null,
                pin.source_excerpt ? createElement('div', {
                    className: 'rounded-xl border border-slate-800 bg-black/20 px-3 py-2 text-xs text-gray-400',
                    text: pin.source_excerpt,
                }) : null,
            ]),
            createElement('label', { className: 'flex items-center gap-2 text-xs text-gray-400 rounded-lg border border-slate-800 bg-black/20 px-3 py-2' }, [
                enabledToggle,
                createElement('span', { text: 'Enabled' }),
            ]),
        ]),
        createElement('div', { className: 'space-y-1' }, [
            createElement('label', { className: 'text-[11px] uppercase tracking-wide text-gray-400', text: 'Label' }),
            labelInput,
        ]),
        createElement('div', { className: 'space-y-1' }, [
            createElement('label', { className: 'text-[11px] uppercase tracking-wide text-gray-400', text: 'Instruction' }),
            instructionInput,
        ]),
        createElement('div', { className: 'flex flex-wrap items-center justify-between gap-3' }, [
            createElement('div', { className: 'flex items-center gap-2' }, [
                createElement('label', { className: 'text-[11px] uppercase tracking-wide text-gray-400', text: 'Scope' }),
                scopeSelect,
            ]),
            createElement('div', { className: 'flex flex-wrap gap-2' }, [
                createActionButton('Open Source', 'fa-arrow-up-right-from-square', async () => {
                    await window.HeartbeatPinUI?.openHeartbeatPinSourceMessage?.(pin.source_chat_file, pin.source_message_id);
                }, 'secondary', !sourceAvailable),
                createActionButton('Save Pin', 'fa-save', async () => {
                    await updateHeartbeatPin({
                        pinId: pin.pin_id,
                        label: labelInput.value,
                        instructionText: instructionInput.value,
                        enabled: !!enabledToggle.checked,
                        scope: scopeSelect.value,
                    });
                    showNotification('Heartbeat pin saved', 'success');
                    await onRefresh();
                }, 'primary', !!pin.archived_at),
                createActionButton('Archive', 'fa-box-archive', async () => {
                    await archiveHeartbeatPin(pin.pin_id);
                    showNotification('Heartbeat pin archived', 'success');
                    await onRefresh();
                }, 'danger', !!pin.archived_at),
            ]),
        ]),
    ]);
    return card;
}

async function renderHeartbeatPinsSection(container = getHeartbeatPinsContainer()) {
    if (!container) {
        return;
    }
    clearElement(container);
    container.appendChild(createElement('div', {
        className: 'flex items-center justify-center py-12 text-sm text-gray-400',
    }, [
        createElement('i', { className: 'fa-solid fa-spinner fa-spin mr-2 text-rose-400' }),
        'Loading Heartbeat pins...',
    ]));
    try {
        const refresh = async () => { await renderHeartbeatPinsSection(container); };
        const payload = await listHeartbeatPins({ includeArchived: SECTION_STATE.includeArchived });
        const allPins = sortPinsForDisplay(payload.pins || []);
        const activeFilter = getHeartbeatPinManagerFilter();
        const sourceIndex = await buildHeartbeatPinSourceIndex(allPins);
        const pins = allPins.filter((pin) => pinMatchesManagerFilter(pin, activeFilter));
        clearElement(container);
        const layout = createElement('div', { className: 'space-y-4' });
        layout.appendChild(buildPinsToolbar({
            onRefresh: refresh,
            activeFilter,
            visibleCount: pins.length,
            totalCount: allPins.length,
        }));
        if (!pins.length) {
            layout.appendChild(buildEmptyState(activeFilter));
        } else {
            pins.forEach((pin) => {
                layout.appendChild(buildPinCard(pin, sourceIndex, refresh));
            });
        }
        container.appendChild(layout);
    } catch (error) {
        clearElement(container);
        container.appendChild(createElement('div', {
            className: 'rounded-2xl border border-red-500/20 bg-red-600/10 px-4 py-6 text-sm text-red-300',
        }, [
            createElement('i', { className: 'fa-solid fa-triangle-exclamation mr-2' }),
            `Failed to load Heartbeat pins: ${error.message}`,
        ]));
    }
}

window.renderHeartbeatPinsSection = renderHeartbeatPinsSection;

export {
    renderHeartbeatPinsSection,
};
