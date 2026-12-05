function normalizeHeartbeatBeatEntries(beats) {
    return Array.isArray(beats) ? beats.filter((beat) => beat && typeof beat === 'object') : [];
}

function createBeatCell(text, className = '') {
    const cell = document.createElement('div');
    cell.className = className;
    cell.textContent = String(text || '—');
    return cell;
}

function renderHeartbeatBeatDebugPane(statusPayload = {}, options = {}) {
    const beats = normalizeHeartbeatBeatEntries(statusPayload.beats);
    const title = String(options.title || 'Beat Inspector');
    const card = document.createElement('div');
    card.className = 'rounded-2xl border border-slate-800 bg-slate-950/80 p-4 space-y-3';

    const header = document.createElement('div');
    header.className = 'space-y-1';
    const heading = document.createElement('h4');
    heading.className = 'text-sm font-bold text-rose-300';
    heading.textContent = title;
    const subheading = document.createElement('p');
    subheading.className = 'text-xs text-gray-400';
    subheading.textContent = 'Durable planner beat journal for the active chat.';
    header.appendChild(heading);
    header.appendChild(subheading);
    card.appendChild(header);

    if (!beats.length) {
        const empty = document.createElement('div');
        empty.className = 'rounded-xl border border-slate-800 bg-black/20 px-3 py-4 text-sm text-gray-500';
        empty.textContent = 'No planner beats have been recorded for this chat yet.';
        card.appendChild(empty);
        return card;
    }

    const grid = document.createElement('div');
    grid.className = 'max-h-80 overflow-y-auto space-y-2';
    beats.forEach((beat) => {
        const row = document.createElement('div');
        row.className = 'rounded-xl border border-slate-800 bg-black/20 p-3 grid grid-cols-1 md:grid-cols-5 gap-2 text-xs';
        row.appendChild(createBeatCell('Beat ' + String(beat.beat_number || '—'), 'font-semibold text-rose-200'));
        row.appendChild(createBeatCell(beat.state || '—', 'text-gray-300'));
        row.appendChild(createBeatCell(beat.decision_kind || 'planner', 'text-gray-400'));
        row.appendChild(createBeatCell(beat.summary_line || beat.decision_reason || beat.last_error || '—', 'text-gray-300 break-all'));
        row.appendChild(createBeatCell(beat.next_due_at || beat.completed_at || beat.started_at || '—', 'text-gray-500 break-all'));
        grid.appendChild(row);
    });
    card.appendChild(grid);
    return card;
}

export {
    normalizeHeartbeatBeatEntries,
    renderHeartbeatBeatDebugPane,
};
