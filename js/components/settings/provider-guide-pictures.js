/*
 * provider-guide-pictures.js -- keypool-b2b: the pictures of the provider
 * guide (provider-guide.js), for the steps where words are not enough.
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-30-keypool-b2b-the-provider-guide.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/provider-guide.md
 *
 * Every picture is OUR OWN drawing: plain shapes and words, never a copy or a
 * trace of a provider's screen (brief point 29). A drawn "key page" is a
 * generic sketch -- a window, a key row, a Create key button -- that fits any
 * provider. Built with createElementNS from the small trees below (no HTML is
 * parsed); colours come from provider-guide.css classes (settings tokens), so
 * nothing here names a colour. Each picture is role="img" with words that say
 * what it shows, for a screen reader.
 */
'use strict';

var NS = 'http://www.w3.org/2000/svg';

/* [tag, attrs, kids...]: kids are trees or a string (the text of a <text>). */
function R(x, y, w, h, cls, rx) {
    return ['rect', { x: x, y: y, width: w, height: h, rx: rx == null ? 6 : rx, 'class': cls }];
}
function T(x, y, words, cls, anchor) {
    return ['text', { x: x, y: y, 'class': cls || 'hr-pic-ink', 'text-anchor': anchor || 'start' }, words];
}
function P(d, cls) { return ['path', { d: d, 'class': cls || 'hr-pic-line' }]; }

/* A pointer arrow at (x, y): where the person presses. */
function pointer(x, y) {
    return P('M' + x + ' ' + y + ' l0 14 l4 -4 l3 7 l3 -1 l-3 -7 l6 0 z', 'hr-pic-pointer');
}

var DRAWINGS = {
    'make-key': {
        words: 'A drawing of a provider\'s key page: press the Create key button, then copy the new key '
            + 'it shows.',
        tree: [
            R(8, 8, 304, 124, 'hr-pic-frame', 10),
            P('M8 30 H312', 'hr-pic-line'),
            ['circle', { cx: 22, cy: 19, r: 4, 'class': 'hr-pic-dot' }],
            ['circle', { cx: 36, cy: 19, r: 4, 'class': 'hr-pic-dot' }],
            R(56, 13, 160, 12, 'hr-pic-field', 6),
            T(64, 22, 'the provider\'s API keys page', 'hr-pic-small'),
            T(22, 52, 'API keys', 'hr-pic-ink hr-pic-strong'),
            R(214, 40, 84, 22, 'hr-pic-accent', 6),
            T(256, 55, 'Create key', 'hr-pic-on-accent', 'middle'),
            pointer(289, 53),
            R(22, 76, 276, 40, 'hr-pic-field', 6),
            T(32, 92, 'Your new key', 'hr-pic-small'),
            T(32, 107, '\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022 7f2a', 'hr-pic-mono'),
            R(254, 86, 34, 20, 'hr-pic-raise', 5),
            T(271, 100, 'Copy', 'hr-pic-small', 'middle')
        ]
    },
    'paste-key': {
        words: 'A drawing of HyperRelay\'s Add an API key box: paste the key, check the provider it picked, '
            + 'then press Add key.',
        tree: [
            R(8, 8, 304, 124, 'hr-pic-frame', 10),
            T(22, 30, 'Add an API key', 'hr-pic-ink hr-pic-strong'),
            T(22, 48, 'Key', 'hr-pic-small'),
            R(22, 52, 276, 18, 'hr-pic-field', 5),
            T(30, 65, '\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022 (pasted)',
                'hr-pic-mono'),
            T(22, 86, 'Provider', 'hr-pic-small'),
            R(22, 90, 170, 18, 'hr-pic-field', 5),
            T(30, 103, 'Picked from the key', 'hr-pic-small'),
            R(218, 100, 80, 22, 'hr-pic-accent', 6),
            T(258, 115, 'Add key', 'hr-pic-on-accent', 'middle'),
            pointer(287, 113)
        ]
    },
    'project-box': {
        words: 'A drawing: copy the project ID from the Google Cloud console\'s project picker into the '
            + 'Google Cloud project box HyperRelay shows beside the key.',
        tree: [
            R(8, 8, 136, 124, 'hr-pic-frame', 10),
            T(18, 28, 'Cloud console', 'hr-pic-ink hr-pic-strong'),
            T(18, 48, 'Project picker', 'hr-pic-small'),
            R(18, 54, 116, 40, 'hr-pic-field', 6),
            T(26, 70, 'Your project', 'hr-pic-small'),
            T(26, 86, 'my-project-123', 'hr-pic-mono hr-pic-mark'),
            P('M146 78 C170 78 170 98 194 98', 'hr-pic-arrow'),
            P('M188 93 l7 5 l-7 5', 'hr-pic-arrow'),
            R(176, 8, 136, 124, 'hr-pic-frame', 10),
            T(186, 28, 'HyperRelay', 'hr-pic-ink hr-pic-strong'),
            T(186, 76, 'Google Cloud project', 'hr-pic-small'),
            R(186, 82, 116, 22, 'hr-pic-field hr-pic-field-on', 5),
            T(194, 97, 'my-project-123', 'hr-pic-mono')
        ]
    },
    'key-pool': {
        words: 'A drawing of a key pool: three keys in a row. The model uses one key at a time and moves on '
            + 'to the next when a key reaches its limit; a resting key comes back later.',
        tree: [
            R(8, 34, 92, 54, 'hr-pic-frame', 8),
            T(54, 56, 'Key 1', 'hr-pic-ink hr-pic-strong', 'middle'),
            T(54, 74, 'resting', 'hr-pic-small', 'middle'),
            P('M102 61 H120', 'hr-pic-arrow'),
            P('M114 56 l7 5 l-7 5', 'hr-pic-arrow'),
            R(122, 34, 92, 54, 'hr-pic-frame hr-pic-frame-on', 8),
            T(168, 56, 'Key 2', 'hr-pic-ink hr-pic-strong', 'middle'),
            T(168, 74, 'in use', 'hr-pic-small hr-pic-mark', 'middle'),
            P('M216 61 H234', 'hr-pic-arrow'),
            P('M228 56 l7 5 l-7 5', 'hr-pic-arrow'),
            R(236, 34, 76, 54, 'hr-pic-frame', 8),
            T(274, 56, 'Key 3', 'hr-pic-ink hr-pic-strong', 'middle'),
            T(274, 74, 'ready', 'hr-pic-small', 'middle'),
            P('M274 92 C274 124 54 124 54 92', 'hr-pic-arrow hr-pic-dashed'),
            T(164, 132, 'back to the start when every key has had a turn', 'hr-pic-small', 'middle'),
            T(164, 22, 'One model, one key at a time', 'hr-pic-small', 'middle')
        ]
    },
    'trial-timeline': {
        words: 'A timeline of Google\'s free trial: sign up; $300 of credit to use within 90 days; the trial '
            + 'ends when the credit is spent or 90 days pass, unless you upgrade; what you made then stops, '
            + 'and is deleted 30 days later.',
        tree: [
            P('M24 62 H296', 'hr-pic-line hr-pic-thick'),
            R(24, 54, 176, 16, 'hr-pic-accent', 8),
            ['circle', { cx: 24, cy: 62, r: 6, 'class': 'hr-pic-dot-on' }],
            ['circle', { cx: 200, cy: 62, r: 6, 'class': 'hr-pic-dot-on' }],
            ['circle', { cx: 296, cy: 62, r: 6, 'class': 'hr-pic-dot' }],
            // above the line: the credit (left), what happens at the end (right)
            T(112, 40, '$300 credit, up to 90 days', 'hr-pic-ink', 'middle'),
            T(296, 24, 'Deleted', 'hr-pic-ink hr-pic-strong', 'end'),
            T(296, 40, 'what you made', 'hr-pic-small', 'end'),
            T(248, 54, '30 days later', 'hr-pic-small', 'middle'),
            // below the line: the start (left), the trial's end (middle)
            T(18, 92, 'Sign up', 'hr-pic-ink hr-pic-strong'),
            T(200, 92, 'Trial ends:', 'hr-pic-ink hr-pic-strong', 'middle'),
            T(200, 106, 'credit spent or 90 days', 'hr-pic-small', 'middle'),
            T(200, 120, '(unless you upgrade)', 'hr-pic-small', 'middle')
        ]
    }
};

var PICTURES = Object.freeze(Object.keys(DRAWINGS));

function build(tree) {
    var node = document.createElementNS(NS, tree[0]);
    var attrs = tree[1] || {};
    Object.keys(attrs).forEach(function (k) { node.setAttribute(k, String(attrs[k])); });
    for (var i = 2; i < tree.length; i++) {
        if (typeof tree[i] === 'string') node.textContent = tree[i];
        else node.appendChild(build(tree[i]));
    }
    return node;
}

/* name -> a new <svg> (role img, its words as the label and title); null for
 * a name with no drawing, or a page that cannot draw SVG (the step's words
 * still say everything). */
function picture(name) {
    var d = Object.prototype.hasOwnProperty.call(DRAWINGS, name) ? DRAWINGS[name] : null;
    if (!d || typeof document === 'undefined' || typeof document.createElementNS !== 'function') return null;
    var svg = build(['svg', { viewBox: '0 0 320 140', role: 'img', 'aria-label': d.words,
        'class': 'hr-guide-pic', focusable: 'false' }]);
    var title = document.createElementNS(NS, 'title');
    title.textContent = d.words;
    svg.appendChild(title);
    d.tree.forEach(function (t) { svg.appendChild(build(t)); });
    svg.setAttribute('data-guide-picture', name);
    return svg;
}

export { PICTURES, picture };
