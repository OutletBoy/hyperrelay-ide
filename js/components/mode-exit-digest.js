// js/components/mode-exit-digest.js
// Confinement T0 (spec 6.6): transient digest card shown when leaving a
// high-autonomy mode. Self-contained; no innerHTML with model text (all
// numbers + fixed labels; textContent only).
const DIGEST_VISIBLE_MS = 12000;

export function renderModeExitDigest(digest) {
    if (!digest || typeof digest !== 'object') return;
    const host = document.createElement('div');
    host.className = 'med-card';
    host.setAttribute('role', 'status');

    const title = document.createElement('div');
    title.className = 'med-title';
    title.textContent = `While in ${digest.exited_mode || 'high-autonomy'} mode:`;
    host.appendChild(title);

    const line = document.createElement('div');
    line.className = 'med-line';
    line.textContent =
        `${digest.auto_ran || 0} auto-ran (would have asked), ` +
        `${digest.carded || 0} asked, ${digest.refused || 0} refused`;
    host.appendChild(line);

    const close = document.createElement('button');
    close.className = 'med-close';
    close.type = 'button';
    close.textContent = 'x';
    close.addEventListener('click', () => host.remove());
    host.appendChild(close);

    document.body.appendChild(host);
    setTimeout(() => host.remove(), DIGEST_VISIBLE_MS);
}
