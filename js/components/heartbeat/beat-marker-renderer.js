function escapeBeatHtml(value) {
    return String(value || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function buildHeartbeatBeatMarkerId(payload) {
    return 'heartbeat-beat-marker-' + String((payload && (payload.heartbeat_beat_id || payload.beat_id)) || 'unknown');
}

function buildHeartbeatBeatMarkerNode(payload = {}) {
    const marker = document.createElement('div');
    marker.id = buildHeartbeatBeatMarkerId(payload);
    marker.className = 'heartbeat-beat-marker rounded-xl border border-rose-500/20 bg-rose-950/30 px-3 py-2 text-xs text-rose-100';
    const beatNumber = Number(payload.heartbeat_beat_number || payload.beat_number || 0);
    const decisionKind = String(payload.decision_kind || '').trim() || 'planner';
    const state = String(payload.state || 'running').trim();
    const summaryLine = String(payload.summary_line || payload.decision_reason || payload.last_error || 'Planner beat updated').trim();
    const nextDueAt = String(payload.next_due_at || '').trim();
    marker.innerHTML = '' +
        '<div class="flex flex-wrap items-center gap-2">' +
        '<span class="font-semibold text-rose-200">Beat ' + escapeBeatHtml(beatNumber || '—') + '</span>' +
        '<span class="rounded-full bg-rose-600/20 px-2 py-0.5 uppercase tracking-wide text-[10px] text-rose-200">' + escapeBeatHtml(state) + '</span>' +
        '<span class="rounded-full bg-slate-900/80 px-2 py-0.5 uppercase tracking-wide text-[10px] text-gray-300">' + escapeBeatHtml(decisionKind) + '</span>' +
        '</div>' +
        '<div class="mt-1 text-sm text-gray-200">' + escapeBeatHtml(summaryLine) + '</div>' +
        (nextDueAt ? '<div class="mt-1 text-[11px] text-gray-400">Next due: <code>' + escapeBeatHtml(nextDueAt) + '</code></div>' : '');
    return marker;
}

export {
    buildHeartbeatBeatMarkerId,
    buildHeartbeatBeatMarkerNode,
};
