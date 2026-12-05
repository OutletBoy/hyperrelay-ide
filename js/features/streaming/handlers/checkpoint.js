import { StreamState } from '../stream-state.js';

/**
 * checkpointHandlers -- context compaction lifecycle events.
 *
 * Closure variables threaded through state: none required.
 * All handlers reference only window.showToast and event data.
 */
export const checkpointHandlers = {
    start: function checkpointStart(state, event) {
        // T1.2: Show user-visible feedback when context summarization begins
        // SRE manifest generation can take 10-30 seconds
        if (typeof window.showToast === 'function') {
            window.showToast('[Checkpoint] Summarizing context before responding...', 'info');
        }
        console.log('[Checkpoint] Summarization triggered:', event.reason || event.message);
    },
    stage: function checkpointStage(state, event) {
        // T1.5: Show stage progress during compaction pipeline
        const stageMessages = {
            'memory_flush': '[Checkpoint] Persisting important context...',
            'sre_manifest': '[Checkpoint] Generating context summary...',
        };
        const msg = stageMessages[event.stage] || event.message || '[Checkpoint] Compacting context...';
        if (typeof window.showToast === 'function') {
            window.showToast(msg, 'info');
        }
        console.log('[T1.5] Stage: ' + event.stage, event);
    },
    complete: function checkpointComplete(state, event) {
        // T1.6: Show actual before->after prompt reduction
        let msg = '[Checkpoint] Context compacted successfully';
        if (event.before_tokens && event.after_tokens) {
            const beforeK = (event.before_tokens / 1000).toFixed(1);
            const afterK = (event.after_tokens / 1000).toFixed(1);
            const pct = Math.round((1 - event.after_tokens / event.before_tokens) * 100);
            msg = '[Checkpoint] Context compacted: ' + beforeK + 'K -> ' + afterK + 'K tokens (' + pct + '% reduction)';
        } else if (event.tokens_saved) {
            const saved = (event.tokens_saved / 1000).toFixed(1) + 'K';
            msg = '[Checkpoint] Context compacted -- saved ' + saved + ' tokens';
        }
        if (event.aborted) {
            msg = '[Checkpoint] Compaction skipped -- not enough messages to summarize';
        }
        if (typeof window.showToast === 'function') {
            window.showToast(msg, event.aborted ? 'warning' : 'success');
        }
        console.log('[T1.5] Compaction complete:', event);
    }
};
