// ================================================================
// T6.8a — Audio Notifications (Web Audio API chime)
// Extracted from index.html lines 986–1049 + state var from line 916
// ================================================================

// State — moved from inline script line 916
let audioNotificationsEnabled = localStorage.getItem('audioNotificationsEnabled') !== 'false'; // Default enabled

/**
 * Phase 33.3: Play notification sound on AI response
 * Creates a pleasant glass ping using Web Audio API
 */
function playNotificationSound() {
    // 1. Check Toggle
    if (!audioNotificationsEnabled) return;

    // 2. Setup Context
    const AudioContext = window.AudioContext || window.webkitAudioContext;
    if (!AudioContext) return;

    try {
        const ctx = new AudioContext();
        const now = ctx.currentTime;

        // 3. Define The "Astral" Chord (C Major 9 - High Tech)
        const freqs = [523.25, 659.25, 783.99, 1174.66]; // C5, E5, G5, D6

        // 4. Master Volume
        const masterGain = ctx.createGain();
        masterGain.connect(ctx.destination);
        masterGain.gain.setValueAtTime(0.05, now);

        freqs.forEach((f, i) => {
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();

            osc.type = i === 3 ? 'triangle' : 'sine';

            // Pitch Slide (Sci-Fi effect)
            osc.frequency.setValueAtTime(f, now);
            osc.frequency.exponentialRampToValueAtTime(f + 12, now + 0.1);

            // Envelope
            const start = now + (i * 0.04); // Tight stagger
            const end = start + 0.6;

            gain.gain.setValueAtTime(0, start);
            gain.gain.linearRampToValueAtTime(0.15, start + 0.02); // Sharp Attack
            gain.gain.exponentialRampToValueAtTime(0.001, end);   // Long Release

            osc.connect(gain);
            gain.connect(masterGain);

            osc.start(start);
            osc.stop(end + 0.1);
        });

        console.log('[Audio] 🔔 Astral notification chord played');
    } catch (error) {
        console.error('[Audio] ❌ Failed to play notification:', error);
    }
}

/**
 * Toggle audio notifications on/off
 */
function toggleAudioNotifications(enabled) {
    audioNotificationsEnabled = enabled;
    localStorage.setItem('audioNotificationsEnabled', enabled ? 'true' : 'false');
    showToast(enabled ? '🔔 Audio notifications enabled' : '🔇 Audio notifications disabled', 'info');
    console.log('[Audio] Notifications', enabled ? 'enabled' : 'disabled');
}

/**
 * Quiet setter for Settings: the row already confirms the change, so no toast.
 * Updates the live flag the chime reads, so the change holds without a reload.
 */
function setAudioNotificationsEnabled(enabled) {
    audioNotificationsEnabled = !!enabled;
    localStorage.setItem('audioNotificationsEnabled', enabled ? 'true' : 'false');
}

function isAudioNotificationsEnabled() {
    return audioNotificationsEnabled;
}

// ── Window Exposures ──
window.playNotificationSound = playNotificationSound;
window.toggleAudioNotifications = toggleAudioNotifications;
window.setAudioNotificationsEnabled = setAudioNotificationsEnabled;
window.isAudioNotificationsEnabled = isAudioNotificationsEnabled;

// ── Exports ──
export {
    playNotificationSound,
    toggleAudioNotifications,
    setAudioNotificationsEnabled,
    isAudioNotificationsEnabled
};
