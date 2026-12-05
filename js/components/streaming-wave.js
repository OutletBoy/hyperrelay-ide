/*
 * Sprint 12.7 Phase 2 -- C5 Streaming Wave
 * DESIGN-SPEC.md Section 11
 */
(function () {
    'use strict';

    const WORDS = [
        'Conjuring', 'Manifesting', 'Channeling', 'Summoning', 'Tinkering',
        'Puttering', 'Noodling', 'Doodling', 'Scribbling', 'Sketching',
        'Drafting', 'Outlining', 'Storyboarding', 'Mapping', 'Charting',
        'Scouting', 'Prowling', 'Sniffing', 'Snooping', 'Composing',
        'Conducting', 'Strumming', 'Humming', 'Jamming', 'Forging',
        'Hammering', 'Chiseling', 'Carving', 'Sculpting', 'Weaving',
        'Threading', 'Knitting', 'Embroidering', 'Spinning', 'Whisking',
        'Whirling', 'Twirling', 'Sashaying', 'Frolicking', 'Gallivanting',
        'Cartwheeling', 'Simmering', 'Blending', 'Infusing', 'Steeping',
        'Mulling', 'Fermenting', 'Kneading', 'Plotting', 'Scheming',
    ];

    function buildStreamingMeta() {
        const wrap = document.createElement('div');
        wrap.className = 'streaming-meta';
        wrap.setAttribute('aria-live', 'polite');

        const wave = document.createElement('div');
        wave.className = 'streaming-wave';
        wave.setAttribute('aria-hidden', 'true');
        for (let i = 0; i < 5; i++) wave.appendChild(document.createElement('span'));
        wrap.appendChild(wave);

        const word = document.createElement('span');
        word.className = 'streaming-word';
        // Random start index so every fresh session doesn't open on the same word
        let idx = Math.floor(Math.random() * WORDS.length);
        word.textContent = WORDS[idx];
        wrap.appendChild(word);

        const interval = setInterval(function () {
            word.setAttribute('data-swapping', 'true');
            setTimeout(function () {
                idx = (idx + 1) % WORDS.length;
                word.textContent = WORDS[idx];
                word.removeAttribute('data-swapping');
            }, 320); // 5000ms cycle; bouncy 320ms swap
        }, 5000);

        wrap.__streamingInterval = interval;
        return wrap;
    }

    function destroyStreamingMeta(wrap) {
        if (wrap && wrap.__streamingInterval) clearInterval(wrap.__streamingInterval);
        if (wrap && wrap.parentNode) wrap.parentNode.removeChild(wrap);
    }

    window.StreamingWave = {
        build: buildStreamingMeta,
        destroy: destroyStreamingMeta,
    };
})();
