import { renderApprovalCardHtml } from './approval-card.js';
import { normalizeHeartbeatBeatEntries, upsertHeartbeatBeatMarker } from './heartbeat/index.js';

const renderedKeys = new Set();
const HEARTBEAT_BEAT_TIMELINE_MODULE = './heartbeat/beat-timeline-controller.js';
const HEARTBEAT_BEAT_DEBUG_MODULE = './heartbeat/beat-debug-pane.js';

function escapeExternalHtml(value) {
    return String(value || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function rememberRenderedKey(key) {
    if (!key) return true;
    if (renderedKeys.has(key)) return false;
    renderedKeys.add(key);
    if (renderedKeys.size > 250) {
        const oldest = renderedKeys.values().next();
        if (!oldest.done) renderedKeys.delete(oldest.value);
    }
    return true;
}

function syncExternalSessionId(sessionId) {
    const value = String(sessionId || '');
    if (!value) return '';
    window.activeAgenticSessionId = value;
    try { localStorage.setItem('lastAgenticSessionId', value); } catch (_) { }
    return value;
}

function resolveExternalSessionId(payload) {
    const sessionId = payload && (payload.session_id || payload.agentic_session_id);
    if (sessionId) return syncExternalSessionId(sessionId);
    if (window.activeAgenticSessionId) return String(window.activeAgenticSessionId);
    try {
        const stored = localStorage.getItem('lastAgenticSessionId') || '';
        return stored ? syncExternalSessionId(stored) : '';
    } catch (_) {
        return '';
    }
}

function appendExternalBubble(contentHtml, options = {}) {
    const chatHistory = document.getElementById('chat-history');
    if (!chatHistory || !contentHtml) return null;
    const bubbleId = options.id || ('heartbeat-ext-' + Date.now() + '-' + Math.random().toString(16).slice(2, 8));
    const title = escapeExternalHtml(options.title || 'Heartbeat');
    const badge = escapeExternalHtml(options.badge || 'Background');
    const bubbleHtml =
        '<div id="' + bubbleId + '" class="ai-message chat-message ai-msg relative group" data-msg-id="' + bubbleId + '">' +
        '<div class="flex items-center justify-between mb-1">' +
        '<div class="flex items-center gap-2">' +
        '<div class="w-5 h-5 rounded bg-purple-500 flex items-center justify-center text-[10px] text-white">' +
        '<i class="fa-solid fa-robot"></i>' +
        '</div>' +
        '<span class="text-xs text-purple-400 font-bold">' + title + '</span>' +
        '<span class="text-[10px] text-gray-600">' + new Date().toLocaleTimeString() + '</span>' +
        '<span class="text-[10px] bg-amber-600/80 text-white px-1.5 py-0.5 rounded font-bold">' + badge + '</span>' +
        '</div>' +
        '</div>' +
        '<div class="text-sm text-gray-300 space-y-2 pl-7 w-full">' + contentHtml + '</div>' +
        '</div>';
    chatHistory.insertAdjacentHTML('beforeend', bubbleHtml);
    const bubble = document.getElementById(bubbleId);
    // A beat arriving follows a person at the bottom and never pulls a
    // reader down (chatscroll).
    if (window.ScrollManager && typeof window.ScrollManager.onContentAdded === 'function') {
        window.ScrollManager.onContentAdded();
    } else {
        chatHistory.scrollTop = chatHistory.scrollHeight;
    }
    return bubble;
}

function buildTaskActionsHtml(actions) {
    if (!Array.isArray(actions) || actions.length === 0) return '';
    return '<ul class="mt-3 space-y-1 text-xs text-gray-300">' + actions.map(function (action) {
        const kind = escapeExternalHtml(action && action.kind ? action.kind : 'task');
        const description = escapeExternalHtml(action && action.description ? action.description : '');
        const risk = escapeExternalHtml(action && action.risk_category ? action.risk_category : 'unknown');
        const target = escapeExternalHtml(action && action.target ? action.target : '');
        return '<li class="rounded bg-black/20 px-2 py-1">' +
            '<span class="font-semibold text-amber-300">' + kind + '</span>' +
            (description ? '<span> — ' + description + '</span>' : '') +
            '<span class="ml-2 text-gray-500">[' + risk + (target ? ' → ' + target : '') + ']</span>' +
            '</li>';
    }).join('') + '</ul>';
}

function renderHeartbeatTaskApprovalCard(payload) {
    const taskId = String(payload.task_id || '');
    const agentId = String(payload.agent_id || '');
    const title = escapeExternalHtml(payload.title || payload.task_type || 'Heartbeat Task');
    const description = escapeExternalHtml(payload.description || payload.message || 'Background task is waiting for approval.');
    const statusText = escapeExternalHtml(payload.message || payload.blocked_reason || 'Waiting for manual approval');
    return '' +
        '<div class="approval-card heartbeat-task-approval-card my-3 p-4 bg-amber-900/40 border border-amber-500/60 rounded-lg" data-task-id="' + escapeExternalHtml(taskId) + '" data-agent-id="' + escapeExternalHtml(agentId) + '">' +
        '<div class="flex items-center gap-2 mb-2">' +
        '<i class="fa-solid fa-shield-halved text-amber-400"></i>' +
        '<span class="text-amber-300 font-semibold">Heartbeat Task Approval Required</span>' +
        '</div>' +
        '<div class="text-sm text-gray-300 mb-3">' +
        '<div class="text-white font-semibold">' + title + '</div>' +
        '<div class="mt-1">' + description + '</div>' +
        '<div class="heartbeat-task-status mt-2 text-xs text-amber-200">' + statusText + '</div>' +
        buildTaskActionsHtml(payload.actions) +
        '</div>' +
        '<div class="flex gap-2">' +
        '<button onclick="approveHeartbeatTask(\'' + escapeExternalHtml(agentId) + '\', \'' + escapeExternalHtml(taskId) + '\')" class="px-4 py-2 bg-green-600 hover:bg-green-500 text-white rounded text-sm font-medium transition-colors">' +
        '<i class="fa-solid fa-check mr-1"></i> Approve Task' +
        '</button>' +
        '<button onclick="rejectHeartbeatTask(\'' + escapeExternalHtml(agentId) + '\', \'' + escapeExternalHtml(taskId) + '\')" class="px-4 py-2 bg-red-600 hover:bg-red-500 text-white rounded text-sm font-medium transition-colors">' +
        '<i class="fa-solid fa-xmark mr-1"></i> Reject Task' +
        '</button>' +
        '</div>' +
        '</div>';
}

function updateHeartbeatTaskCard(payload) {
    const taskId = String(payload.task_id || '');
    if (!taskId) return;
    const card = document.querySelector('.heartbeat-task-approval-card[data-task-id="' + taskId.replace(/"/g, '\\"') + '"]');
    if (!card) return;
    const statusLine = card.querySelector('.heartbeat-task-status');
    if (statusLine) {
        statusLine.textContent = payload.message || payload.blocked_reason || payload.status || 'Updated';
    }
    if (payload.status !== 'waiting_authorization') {
        card.querySelectorAll('button').forEach(function (button) {
            button.disabled = true;
        });
    }
}

function renderExternalToolApproval(payload) {
    const sessionId = resolveExternalSessionId(payload);
    if (!sessionId) return;
    let paramsKey = '';
    try { paramsKey = JSON.stringify(payload && payload.params ? payload.params : {}); } catch (_) { }
    const renderKey = 'approval:' + sessionId + ':' + String(payload && payload.tool ? payload.tool : '') + ':' + paramsKey;
    if (!rememberRenderedKey(renderKey)) return;
    const html = renderApprovalCardHtml({ ...payload, session_id: sessionId });
    appendExternalBubble(html, {
        id: 'heartbeat-approval-' + sessionId,
        title: payload.agent_id || 'Heartbeat',
        badge: 'Heartbeat',
    });
}

function renderExternalToolResult(payload) {
    if (!payload || !payload.diff || !payload.staged || !window.DiffViewer || typeof window.DiffViewer.renderDiffWidget !== 'function') {
        return;
    }
    const callId = String(payload.call_id || payload.id || '');
    const renderKey = 'tool_result:' + callId;
    if (!rememberRenderedKey(renderKey)) return;
    const sessionId = resolveExternalSessionId(payload);
    const diffHtml = window.DiffViewer.renderDiffWidget(
        payload.diff,
        callId,
        sessionId,
        {
            staged: true,
            sessionId: sessionId,
            filepath: payload.staged_filepath || payload.filepath || (payload.diff && payload.diff.filepath) || '',
            callId: callId,
        }
    );
    if (!diffHtml) return;
    const bubble = appendExternalBubble(diffHtml, {
        id: 'heartbeat-tool-result-' + (callId || Date.now()),
        title: payload.tool || 'Heartbeat',
        badge: 'Heartbeat',
    });
    if (bubble && window.DiffViewer && typeof window.DiffViewer.bindDiffActions === 'function') {
        window.DiffViewer.bindDiffActions(bubble);
    }
}

function renderExternalStagingFlush(payload) {
    const acceptedCount = payload && payload.accepted_count ? payload.accepted_count : 0;
    const acceptedFiles = Array.isArray(payload && payload.accepted_files) ? payload.accepted_files : [];
    const acceptedRecords = Array.isArray(payload && payload.accepted_records) ? payload.accepted_records : [];
    const undoMap = payload && payload.undo_map ? payload.undo_map : {};
    const undoMapByCallId = payload && payload.undo_map_by_call_id ? payload.undo_map_by_call_id : {};
    const errors = Array.isArray(payload && payload.errors) ? payload.errors : [];
    const fromAgent = payload && payload.from_agent ? payload.from_agent : 'Heartbeat';
    const reason = payload && payload.reason ? payload.reason : 'auto_pilot';

    if (!window._stagingFlushData) window._stagingFlushData = {};
    for (const [key, meta] of Object.entries(undoMap)) {
        window._stagingFlushData[key] = meta;
    }

    if (!window._stagingFlushDataByCallId) window._stagingFlushDataByCallId = {};
    for (const [callId, meta] of Object.entries(undoMapByCallId)) {
        if (callId) window._stagingFlushDataByCallId[callId] = meta;
    }

    if (typeof window._persistStagingFlush === 'function') window._persistStagingFlush();

    if (window.DiffViewer && typeof window.DiffViewer.markAutoAccepted === 'function') {
        const stagedWidgets = document.querySelectorAll('.diff-widget.diff-staged[data-staging-filepath]');
        if (acceptedRecords.length > 0) {
            for (const rec of acceptedRecords) {
                const recFilepath = rec.filepath || '';
                const recCallId = rec.call_id || rec.checkpoint_msg_id || '';
                const recUndoMeta =
                    (recCallId && undoMapByCallId[recCallId]) ||
                    (recFilepath && undoMap[recFilepath]) ||
                    rec || {};

                if (recCallId) {
                    window._stagingFlushDataByCallId[recCallId] = {
                        filepath: recFilepath,
                        resolved_path: recUndoMeta.resolved_path || rec.resolved_path || '',
                        checkpoint_msg_id: recUndoMeta.checkpoint_msg_id || rec.checkpoint_msg_id || recCallId,
                        call_id: recCallId,
                    };
                }

                stagedWidgets.forEach(function (widget) {
                    const acceptBtn = widget.querySelector('.diff-accept-btn');
                    const rejectBtn = widget.querySelector('.diff-reject-btn');
                    const widgetCallId =
                        (acceptBtn && acceptBtn.dataset ? acceptBtn.dataset.callId : '') ||
                        (rejectBtn && rejectBtn.dataset ? rejectBtn.dataset.callId : '');
                    const widgetFilepath = widget.getAttribute('data-staging-filepath') || '';
                    if ((recCallId && widgetCallId === recCallId) || (!recCallId && recFilepath && widgetFilepath === recFilepath)) {
                        window.DiffViewer.markAutoAccepted(widget, recUndoMeta);
                    }
                });
            }
        } else if (acceptedFiles.length > 0) {
            stagedWidgets.forEach(function (widget) {
                const widgetFilepath = widget.getAttribute('data-staging-filepath') || '';
                if (widgetFilepath && acceptedFiles.includes(widgetFilepath)) {
                    window.DiffViewer.markAutoAccepted(widget, undoMap[widgetFilepath] || {});
                }
            });
        }
    }

    if (window.StagingManager && typeof window.StagingManager.onAutoAccept === 'function') {
        window.StagingManager.onAutoAccept(acceptedCount, acceptedFiles);
    }

    if (acceptedCount > 0 && typeof window.showToast === 'function') {
        const label = reason === 'handoff_chain_completion'
            ? `Auto-accepted ${acceptedCount} file${acceptedCount > 1 ? 's' : ''} (Heartbeat chain complete)`
            : `Auto-accepted ${acceptedCount} file${acceptedCount > 1 ? 's' : ''} in Heartbeat from ${fromAgent}`;
        window.showToast(label, 'success');
    }
    if (errors.length > 0 && typeof window.showToast === 'function') {
        window.showToast(`${errors.length} Heartbeat auto-accept error${errors.length > 1 ? 's' : ''}`, 'warning');
    }
}

function renderHeartbeatTaskUpdate(payload) {
    if (!payload || !payload.task_id) return;
    if (payload.status === 'waiting_authorization') {
        const renderKey = 'heartbeat-task:' + payload.task_id;
        if (!rememberRenderedKey(renderKey)) {
            updateHeartbeatTaskCard(payload);
            return;
        }
        appendExternalBubble(renderHeartbeatTaskApprovalCard(payload), {
            id: 'heartbeat-task-' + payload.task_id,
            title: payload.title || payload.task_type || 'Heartbeat Task',
            badge: 'Approve Mode',
        });
        return;
    }
    updateHeartbeatTaskCard(payload);
}

function renderHeartbeatBeatSummary(payload) {
    const beats = normalizeHeartbeatBeatEntries([payload]);
    if (!beats.length) return;
    const beat = beats[0];
    const visibility = String((beat && beat.heartbeat_timeline_visibility) || (payload && payload.heartbeat_timeline_visibility) || '').trim();
    if (visibility !== 'marker') return;
    upsertHeartbeatBeatMarker({
        ...beat,
        stream_source: 'heartbeat',
        heartbeat_timeline_visibility: 'marker',
    });
}

function renderHeartbeatError(payload) {
    const taskId = String(payload && payload.task_id ? payload.task_id : 'runtime');
    const renderKey = 'heartbeat-error:' + taskId + ':' + String(payload && payload.error ? payload.error : '');
    if (!rememberRenderedKey(renderKey)) return;
    const html = '<div class="rounded-lg border border-red-500/50 bg-red-900/20 px-3 py-2 text-sm text-red-200">' +
        escapeExternalHtml(payload && payload.error ? payload.error : 'Heartbeat background task failed') +
        '</div>';
    appendExternalBubble(html, {
        id: 'heartbeat-error-' + taskId,
        title: 'Heartbeat Error',
        badge: 'Heartbeat',
    });
}

async function postHeartbeatTaskDecision(url, agentId, taskId, reason) {
    const response = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            agent_id: agentId,
            task_id: taskId,
            reason: reason || undefined,
        }),
    });
    const data = await response.json();
    if (!response.ok || data.ok === false) {
        throw new Error(data.error || 'Heartbeat task decision failed');
    }
    return data;
}

async function approveHeartbeatTask(agentId, taskId) {
    try {
        await postHeartbeatTaskDecision('/api/heartbeat/tasks/approve', agentId, taskId);
        updateHeartbeatTaskCard({ task_id: taskId, status: 'queued', message: 'Approved — background task resuming' });
        if (typeof window.showToast === 'function') window.showToast('Heartbeat task approved', 'success');
    } catch (error) {
        if (typeof window.showToast === 'function') window.showToast(error.message || 'Heartbeat task approval failed', 'error');
    }
}

async function rejectHeartbeatTask(agentId, taskId) {
    try {
        await postHeartbeatTaskDecision('/api/heartbeat/tasks/reject', agentId, taskId, 'User rejected Heartbeat task');
        updateHeartbeatTaskCard({ task_id: taskId, status: 'blocked', message: 'Rejected — task blocked' });
        if (typeof window.showToast === 'function') window.showToast('Heartbeat task rejected', 'success');
    } catch (error) {
        if (typeof window.showToast === 'function') window.showToast(error.message || 'Heartbeat task rejection failed', 'error');
    }
}

function handleExternalStreamEvent(event) {
    const detail = event && event.detail ? event.detail : {};
    const type = detail.type || '';
    const payload = detail.payload || {};
    if (!HEARTBEAT_BEAT_TIMELINE_MODULE || !HEARTBEAT_BEAT_DEBUG_MODULE) return;
    if (type === 'approval_required') {
        renderExternalToolApproval(payload);
    } else if (type === 'tool_result') {
        renderExternalToolResult(payload);
    } else if (type === 'staging_flush') {
        renderExternalStagingFlush(payload);
    } else if (type === 'heartbeat_task_update') {
        renderHeartbeatTaskUpdate(payload);
    } else if (type === 'heartbeat_beat_summary') {
        renderHeartbeatBeatSummary(payload);
    } else if (type === 'heartbeat_session_summary') {
        resolveExternalSessionId(payload);
    } else if (type === 'heartbeat_error') {
        renderHeartbeatError(payload);
    } else if (type === 'heartbeat_status' && payload && payload.session_id) {
        resolveExternalSessionId(payload);
    }
}

document.addEventListener('hyperrelay:external_stream_event', handleExternalStreamEvent);
window.approveHeartbeatTask = approveHeartbeatTask;
window.rejectHeartbeatTask = rejectHeartbeatTask;
