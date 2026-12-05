// js/components/chat-model-plan-mark.js
// modeldefaults-c2 (R3): drop the chat model-list cache for a seat when a turn
// fails with code === 'model_not_on_plan', so reopening the chat model menu
// fetches the freshly marked list without waiting for a reload.
// Loaded as a classic <script> right after js/components/chat-model-menu.js.
(function () {
    'use strict';

    function handleTurnError(ev) {
        var detail = ev && ev.detail ? ev.detail : null;
        if (!detail || detail.code !== 'model_not_on_plan') return;
        var agentId = (typeof detail.agent_id === 'string' && detail.agent_id.trim())
            ? detail.agent_id.trim()
            : (typeof window.activeAgentId === 'string' ? window.activeAgentId.trim() : '');
        if (!agentId) return;
        if (typeof window.clearChatModelListCache === 'function') {
            try {
                window.clearChatModelListCache(agentId);
            } catch (_) { /* non-fatal */ }
        }
    }

    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
        document.addEventListener('hr:turnError', handleTurnError);
    }

    window.ChatModelPlanMark = {
        handleTurnError: handleTurnError,
    };
})();
