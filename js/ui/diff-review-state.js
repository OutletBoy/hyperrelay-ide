const DiffReviewState = (() => {
    function _removeOverlay(widget) {
        const existingOverlay = widget.querySelector('.diff-status-overlay');
        if (existingOverlay) existingOverlay.remove();
    }

    function _normalizeMeta(meta) {
        return meta && typeof meta === 'object' ? meta : {};
    }

    function _normalizeStats(stats) {
        const value = stats && typeof stats === 'object' ? stats : {};
        return {
            additions: Number(value.additions || 0),
            deletions: Number(value.deletions || 0),
        };
    }

    function applyRejectedStagedState(widget, meta) {
        if (!widget) return;

        const details = _normalizeMeta(meta);
        const filepath = details.filepath || widget.getAttribute('data-staging-filepath') || widget.getAttribute('data-filepath') || '';
        const callId = details.call_id || details.callId || '';
        const sessionId = details.session_id || details.sessionId || '';
        const changeType = details.change_type || details.changeType || 'modify';
        const stats = _normalizeStats(details.stats);

        widget.classList.add('diff-reverted');
        widget.classList.remove('diff-staged', 'diff-accepted');
        if (filepath) widget.setAttribute('data-staging-filepath', filepath);

        _removeOverlay(widget);

        const acceptBtn = widget.querySelector('.diff-accept-btn');
        if (acceptBtn) {
            acceptBtn.classList.remove('diff-btn-done');
            acceptBtn.disabled = false;
            acceptBtn.textContent = '↻ Re-stage';
            acceptBtn.title = 'Restore this rejected change to staged review';
            acceptBtn.dataset.restage = 'true';
            acceptBtn.dataset.staged = 'true';
            if (filepath) acceptBtn.dataset.stagingFilepath = filepath;
            if (sessionId) acceptBtn.dataset.sessionId = sessionId;
            if (callId) acceptBtn.dataset.callId = callId;
            acceptBtn.dataset.changeType = changeType;
            acceptBtn.dataset.diffStats = JSON.stringify(stats);
            delete acceptBtn.dataset.reapply;
            delete acceptBtn.dataset.reapplyKey;
        }

        const rejectBtn = widget.querySelector('.diff-reject-btn');
        if (rejectBtn) {
            rejectBtn.classList.add('diff-btn-reverted');
            rejectBtn.disabled = true;
            rejectBtn.textContent = '✗ Rejected';
            rejectBtn.title = 'Change rejected — file stays unchanged';
            rejectBtn.dataset.staged = 'true';
            if (filepath) rejectBtn.dataset.stagingFilepath = filepath;
            if (sessionId) rejectBtn.dataset.sessionId = sessionId;
            if (callId) rejectBtn.dataset.callId = callId;
        }

        const status = document.createElement('div');
        status.className = 'diff-status-overlay diff-status-reverted';
        status.textContent = '✗ Change rejected';
        widget.appendChild(status);
    }

    function restoreStagedReviewState(widget, meta) {
        if (!widget) return;

        const details = _normalizeMeta(meta);
        const filepath = details.filepath || widget.getAttribute('data-staging-filepath') || widget.getAttribute('data-filepath') || '';
        const callId = details.call_id || details.callId || '';
        const sessionId = details.session_id || details.sessionId || '';

        widget.classList.remove('diff-reverted', 'diff-accepted');
        widget.classList.add('diff-staged');
        if (filepath) widget.setAttribute('data-staging-filepath', filepath);

        _removeOverlay(widget);

        const acceptBtn = widget.querySelector('.diff-accept-btn');
        if (acceptBtn) {
            acceptBtn.classList.remove('diff-btn-done', 'diff-btn-reverted');
            acceptBtn.disabled = false;
            acceptBtn.textContent = '✓ Confirm';
            acceptBtn.title = 'Accept staged change and write to disk (Ctrl+E)';
            acceptBtn.dataset.staged = 'true';
            if (filepath) acceptBtn.dataset.stagingFilepath = filepath;
            if (sessionId) acceptBtn.dataset.sessionId = sessionId;
            if (callId) acceptBtn.dataset.callId = callId;
            delete acceptBtn.dataset.restage;
            delete acceptBtn.dataset.reapply;
            delete acceptBtn.dataset.reapplyKey;
        }

        const rejectBtn = widget.querySelector('.diff-reject-btn');
        if (rejectBtn) {
            rejectBtn.classList.remove('diff-btn-reverted');
            rejectBtn.disabled = false;
            rejectBtn.textContent = '✗ Reject';
            rejectBtn.title = 'Reject staged change — file stays unchanged (Ctrl+Shift+E)';
            rejectBtn.dataset.staged = 'true';
            if (filepath) rejectBtn.dataset.stagingFilepath = filepath;
            if (sessionId) rejectBtn.dataset.sessionId = sessionId;
            if (callId) rejectBtn.dataset.callId = callId;
        }
    }

    return {
        applyRejectedStagedState,
        restoreStagedReviewState,
    };
})();

window.DiffReviewState = DiffReviewState;
