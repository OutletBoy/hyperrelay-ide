// js/components/context-wheel-budget-save.js
// ContextWheel.prototype.saveChatBudget -- the Chat budget slider's save.
// Its own file (permsafe-B R2) because ContextWheel.js is over the sec-9 size
// ceiling. index.html loads it right after ContextWheel.js; the slider in
// openCheckpointModal calls wheel.saveChatBudget after a 500 ms pause.
//
// A save that did not land says why (window.hrSaveRefusal,
// js/utils/save-refusal.js: a refused save names the file a running command
// changed) and the wheel keeps the budget that is stored.

ContextWheel.prototype.saveChatBudget = async function (newSoftLimit, newChatBudget) {
    try {
        const res = await fetch('/api/config/soft_limit', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ soft_limit: newSoftLimit, baseline_overhead: this.baselineOverhead || 0, model_limit: this.limit || 200000 })
        });
        if (res.ok) {
            const data = await res.json();
            this.softLimit = data.soft_limit || newSoftLimit;
            // T1.6 RC4: Sync dynamic_min from backend response
            if (data.dynamic_min) this.dynamicMin = data.dynamic_min;
            this.updateWheel();
            if (typeof showToast === 'function') {
                showToast(`Chat budget set to ${this.formatTokens(newChatBudget)}`, 'success');
            }
        } else {
            const said = await window.hrSaveRefusal(res, 'Chat budget not saved');
            if (typeof showToast === 'function') showToast(said, 'error');
        }
    } catch (err) {
        console.error('[ContextWheel] Failed to save chat budget:', err);
    }
};
