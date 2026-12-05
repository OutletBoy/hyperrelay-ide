// js/components/poll-history/widgets.js
// pollhistmono (2026-09-25): split out of js/components/poll-history.js,
// which stays the entry file every importer uses and publishes these on
// window. Post-render widget set-up (patch diffs, syntax highlight, music
// cards, diff-viewer actions) and the scroll-to-bottom helper.

// ========== PHASE 32: IDEMPOTENT WIDGET INITIALIZER ==========
// Safely initializes dynamic components - uses data-initialized guards
function initializeDynamicWidgets() {
    // 1. Patch Diff Previews (only uninitialized cards)
    document.querySelectorAll('.patch-card:not([data-initialized])').forEach(card => {
        card.setAttribute('data-initialized', 'true'); // Guard first!

        const containerId = card.getAttribute('data-diff-container');
        const encodedFilepath = card.getAttribute('data-encoded-filepath');
        const encodedSearch = card.getAttribute('data-encoded-search');
        const encodedReplace = card.getAttribute('data-encoded-replace');

        if (containerId && encodedFilepath && encodedSearch && encodedReplace) {
            renderPatchDiff(containerId, encodedFilepath, encodedSearch, encodedReplace);
        }
    });

    // 2. Syntax Highlighting (guard: .hljs class presence)
    if (typeof hljs !== 'undefined') {
        document.querySelectorAll('pre code:not(.hljs)').forEach(block => {
            hljs.highlightElement(block);
        });
    }

    // 3. Music WaveSurfers (only uninitialized cards)
    if (typeof WaveSurfer !== 'undefined') {
        document.querySelectorAll('.music-card:not([data-initialized])').forEach(card => {
            card.setAttribute('data-initialized', 'true'); // Guard first!

            const src = card.getAttribute('data-src');
            const uniqueId = card.getAttribute('data-id');
            const waveformId = `waveform-${uniqueId}`;
            const playBtn = card.querySelector('.play-btn-control');
            const loadingOverlay = card.querySelector('.loading-overlay');
            const timeDisplay = card.querySelector('.time-display');
            const currentTimeEl = timeDisplay?.querySelector('.current-time');
            const durationTimeEl = timeDisplay?.querySelector('.duration-time');

            console.log('[Music] Initializing WaveSurfer for:', src);

            try {
                const wavesurfer = WaveSurfer.create({
                    container: `#${waveformId}`,
                    waveColor: '#22d3ee',
                    progressColor: '#0891b2',
                    cursorColor: '#06b6d4',
                    barWidth: 3,
                    barRadius: 3,
                    cursorWidth: 2,
                    height: 96,
                    barGap: 2,
                    responsive: true,
                    normalize: true,
                    interact: true
                });

                wavesurfer.load(src);

                const formatTime = (seconds) => {
                    const mins = Math.floor(seconds / 60);
                    const secs = Math.floor(seconds % 60);
                    return `${mins}:${secs.toString().padStart(2, '0')}`;
                };

                if (playBtn) {
                    playBtn.addEventListener('click', () => wavesurfer.playPause());
                }

                wavesurfer.on('play', () => {
                    if (playBtn) playBtn.innerHTML = '<i class="fa-solid fa-pause text-sm"></i>';
                });
                wavesurfer.on('pause', () => {
                    if (playBtn) playBtn.innerHTML = '<i class="fa-solid fa-play text-sm"></i>';
                });
                wavesurfer.on('finish', () => {
                    if (playBtn) playBtn.innerHTML = '<i class="fa-solid fa-play text-sm"></i>';
                });
                wavesurfer.on('timeupdate', (currentTime) => {
                    if (currentTimeEl) currentTimeEl.textContent = formatTime(currentTime);
                });
                wavesurfer.on('ready', () => {
                    console.log('[Music] ✅ Waveform ready:', src);
                    if (loadingOverlay) loadingOverlay.style.display = 'none';
                    const duration = wavesurfer.getDuration();
                    if (durationTimeEl) durationTimeEl.textContent = formatTime(duration);
                    if (currentTimeEl) currentTimeEl.textContent = '0:00';
                });
                wavesurfer.on('error', (err) => {
                    console.error('[Music] ❌ Failed to load:', src, err);
                    if (loadingOverlay) {
                        loadingOverlay.innerHTML = '<div class="text-red-400 text-xs">Failed to load audio</div>';
                    }
                });
            } catch (err) {
                console.error('[Music] WaveSurfer init error:', err);
            }
        });
    }

    // Note: Patch Apply/Undo buttons use Global Event Delegation (Step 1)
    // No need to attach individual listeners here anymore

    // 4. Phase 29: Bind diff viewer Accept/Reject actions and reconcile widget states.
    // BUG-11 FIX: Without this, _asyncCheckStagingStatus never fires after refresh,
    // leaving auto-accepted widgets stuck in "Confirm/Revert" state.
    if (window.DiffViewer) {
        var chatContainer = document.getElementById('chat-history');
        if (chatContainer) window.DiffViewer.bindDiffActions(chatContainer);
    }
}

// Phase 34: Robust Scroll Anchoring
// Phase 24: Delegates to ScrollManager when available.
// Every caller of this global announces content that ARRIVED (relay and
// tool-continuation stream chunks, auto-pilot summaries, a poll render), so
// it follows a person at the bottom and shows the "new messages" badge to a
// person reading above, never pulling them down (chatscroll, 2026-09-24).
// A person's own action forces the scroll through
// ScrollManager.scrollToBottom(true) instead.
function scrollToBottom(behavior = 'smooth') {
    if (window.ScrollManager) {
        window.ScrollManager.onContentAdded();
        return;
    }
    const chatContainer = document.getElementById('chat-history');
    if (!chatContainer) return;

    // 1. Immediate Scroll (Action)
    chatContainer.scrollTop = chatContainer.scrollHeight;

    // 2. Deferred Scroll (For images/markdown resizing)
    requestAnimationFrame(() => {
        chatContainer.scrollTop = chatContainer.scrollHeight;
    });
}

export { initializeDynamicWidgets, scrollToBottom };
