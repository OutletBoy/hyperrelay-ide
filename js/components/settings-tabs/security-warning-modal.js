// js/components/settings-tabs/security-warning-modal.js
//
// The rider-13 three-part warning gate, shown before ANY control in the Security tab
// removes a protection.
//
// WHY IT EXISTS AS ONE COMPONENT. Rider 13 requires the same three sections, in the
// same order, on every safety toggle: (1) WHY YOU MIGHT -- the honest legitimate
// reason someone would switch this off; (2) THE DANGERS -- what specifically becomes
// possible; (3) WHAT YOU LOSE -- the named capability that stops working. Then the
// liability disclaimer, then the confirm. Written per-toggle, those sections drift:
// one gets a fourth heading, another loses its "why", and the shape the user learns
// to read stops being a shape. One component, fed by copy that travels WITH the
// thing being switched off, is how the contract survives contact with a tenth toggle.
//
// NO TYPED WORD (design R-4). The typed phrase stays master-disable-only. Eight typed
// rituals would ritualize the ritual away: a person who types "disable overseer" for
// the eighth time this week is no longer reading. An explicit confirm button, on a
// modal whose default focus is Cancel, is the calibrated friction here -- and the
// escalation to a typed word remains available and meaningful precisely because it is
// reserved.
//
// THE "WHY YOU MIGHT" SECTION IS NOT DECORATION. A warning that only threatens gets
// dismissed as noise, and a user who believes the app is crying wolf stops reading
// all of them -- including the one that mattered. Naming the legitimate reason first
// is what makes the danger section credible.
//
// Foundation-then-scoping (frontend-design sec-8): a modal first -- overlay, focus
// trap, Escape-cancels, Cancel focused, same as the family -- with the warning theme
// layered on as an amber eyebrow and a rose confirm. Distinct from security-alert.js
// on purpose: that one is an ALARM about something the app stopped, this one is a
// deliberate act by the person at the keyboard.
//
// createElement throughout (sec-9: no structural innerHTML). Every string arrives
// from the caller and lands via textContent.

(function () {
    'use strict';

    var _overlay = null;
    var _lastFocused = null;
    var _onKeydown = null;

    function _mountRoot() {
        return document.getElementById('security-warning-root') || document.body;
    }

    function _teardown() {
        if (_onKeydown) {
            document.removeEventListener('keydown', _onKeydown, true);
            _onKeydown = null;
        }
        if (_overlay && _overlay.parentNode) _overlay.parentNode.removeChild(_overlay);
        _overlay = null;
        if (_lastFocused && typeof _lastFocused.focus === 'function') {
            try { _lastFocused.focus(); } catch (e) { /* element gone -- non-fatal */ }
        }
        _lastFocused = null;
    }

    function _el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text != null) node.textContent = text;
        return node;
    }

    // One of the three required sections. Rendered even when the caller supplies no
    // text for it -- with an explicit "not written yet" line rather than silence, so
    // a class whose copy has not caught up is VISIBLE as a gap instead of quietly
    // shipping a two-part warning that still looks complete.
    function _section(heading, text, missingNote) {
        var wrap = _el('div', 'mt-4');
        wrap.appendChild(_el('div',
            'text-xs font-semibold uppercase tracking-wide text-gray-400', heading));
        wrap.appendChild(_el('p', 'mt-1 text-sm text-gray-200',
            (text && String(text).trim()) ? text : missingNote));
        return wrap;
    }

    /**
     * Open the warning gate.
     *
     * @param {object} opts
     * @param {string} opts.title          -- what is being switched off, in the user's words.
     * @param {string} opts.whyYouMight    -- rider-13 part 1.
     * @param {string} opts.dangers        -- rider-13 part 2.
     * @param {string} opts.whatYouLose    -- rider-13 part 3.
     * @param {string} [opts.consequence]  -- the server-COMPUTED current-state line.
     * @param {string} [opts.footnote]     -- cross-class facts shown under the three parts.
     * @param {string} [opts.disclaimer]   -- the liability line.
     * @param {string} [opts.confirmLabel] -- defaults to "Switch it off".
     * @param {string} [opts.cancelLabel]  -- defaults to "Keep it on". Symmetric with
     *   confirmLabel: a caller that names the thing being switched off in one button
     *   and not the other leaves the safe answer the vaguer of the two.
     * @param {function} opts.onConfirm    -- invoked once, only on an explicit confirm.
     * @param {function} [opts.onCancel]   -- invoked on Escape / Cancel / backdrop.
     */
    function open(opts) {
        opts = opts || {};
        var onConfirm = typeof opts.onConfirm === 'function' ? opts.onConfirm : function () {};
        var onCancel = typeof opts.onCancel === 'function' ? opts.onCancel : function () {};

        // Never stack consent gates.
        if (_overlay) { onCancel(); return; }
        _lastFocused = document.activeElement;

        var overlay = _el('div',
            'fixed inset-0 z-[75] flex items-center justify-center bg-black/70 p-4');
        overlay.setAttribute('data-sec-warn-overlay', '1');
        overlay.setAttribute('role', 'presentation');

        var modal = _el('div',
            'w-full max-w-xl overflow-y-auto rounded-xl border border-amber-500/50 '
            + 'bg-[#1a1a1d] p-6 shadow-2xl');
        modal.style['max-height'] = '85vh';
        modal.setAttribute('role', 'dialog');
        modal.setAttribute('aria-modal', 'true');
        modal.setAttribute('aria-labelledby', 'sec-warn-title');
        modal.setAttribute('aria-describedby', 'sec-warn-body');

        // Eyebrow -- colour PAIRED with a glyph and words.
        var eyebrow = _el('div',
            'flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-amber-300');
        eyebrow.setAttribute('data-sec-warn-eyebrow', '1');
        var glyph = _el('i', 'fa-solid fa-triangle-exclamation');
        glyph.setAttribute('aria-hidden', 'true');
        eyebrow.appendChild(glyph);
        eyebrow.appendChild(_el('span', '', 'Removing a protection'));

        var title = _el('h2', 'mt-3 text-lg font-bold text-white',
            opts.title || 'Switch off this protection?');
        title.setAttribute('id', 'sec-warn-title');

        var body = _el('div', '');
        body.setAttribute('id', 'sec-warn-body');
        body.setAttribute('data-sec-warn-body', '1');
        // The three parts, in rider 13's order, always.
        body.appendChild(_section('Why you might', opts.whyYouMight,
            'No legitimate reason to switch this off has been written down yet.'));
        body.appendChild(_section('The dangers', opts.dangers,
            'The specific risk of switching this off has not been written down yet. '
            + 'Treat it as unknown.'));
        body.appendChild(_section('What you lose', opts.whatYouLose,
            'What stops working has not been written down yet.'));

        // THE COMPUTED CONSEQUENCE LINE (e2-s1 R3). Everything above it is copy that
        // was true when it was written; this one sentence was computed just now, from
        // the measured co-occurrence matrix joined against the user's live denylist.
        // It therefore answers the only question the three static sections cannot --
        // "does switching this off change anything for ME, right now" -- and it lands
        // here, at the commit, rather than on the row where the user is still browsing.
        //
        // ABOVE the footnote, deliberately: the specific current-state answer first,
        // the general mode rule after it. QUIET, also deliberately: it is orienting
        // information, not an alarm, and this modal reserves its loud register for the
        // rose confirm. It borrows the footnote's exact geometry so the two read as
        // siblings, and separates on hue alone -- sky for "derived from measurement",
        // slate for "the standing rule".
        //
        // Absent when the server sent nothing. A box saying nothing is worse than no
        // box: it reads as a sentence that failed to load.
        if (opts.consequence) {
            var consequence = _el('p',
                'mt-4 rounded-lg border border-sky-500/30 bg-sky-500/5 p-3 text-xs '
                + 'text-sky-100/85', opts.consequence);
            consequence.setAttribute('data-sec-warn-consequence', '1');
            body.appendChild(consequence);
        }

        if (opts.footnote) {
            var note = _el('p',
                'mt-4 rounded-lg border border-slate-700 bg-black/30 p-3 text-xs text-gray-400',
                opts.footnote);
            note.setAttribute('data-sec-warn-footnote', '1');
            body.appendChild(note);
        }

        if (opts.disclaimer) {
            var disc = _el('p', 'mt-3 text-xs text-gray-500', opts.disclaimer);
            disc.setAttribute('data-sec-warn-disclaimer', '1');
            body.appendChild(disc);
        }

        var actions = _el('div', 'mt-6 flex items-center justify-end gap-3');
        var cancelBtn = _el('button',
            'rounded-lg border border-slate-600 px-4 py-2 text-sm font-semibold '
            + 'text-gray-200 transition-all hover:border-slate-400 focus:outline-none '
            + 'focus:ring-2 focus:ring-slate-300',
            opts.cancelLabel || 'Keep it on');
        cancelBtn.type = 'button';
        cancelBtn.setAttribute('data-sec-warn-action', 'cancel');
        var confirmBtn = _el('button',
            'rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white '
            + 'transition-all hover:bg-rose-500 focus:outline-none focus:ring-2 '
            + 'focus:ring-rose-300 focus:ring-offset-2 focus:ring-offset-[#1a1a1d]',
            opts.confirmLabel || 'Switch it off');
        confirmBtn.type = 'button';
        confirmBtn.setAttribute('data-sec-warn-action', 'confirm');
        actions.appendChild(cancelBtn);
        actions.appendChild(confirmBtn);

        modal.appendChild(eyebrow);
        modal.appendChild(title);
        modal.appendChild(body);
        modal.appendChild(actions);
        overlay.appendChild(modal);
        _mountRoot().appendChild(overlay);
        _overlay = overlay;

        function cancel() { _teardown(); onCancel(); }
        function confirm() { _teardown(); onConfirm(); }

        cancelBtn.addEventListener('click', cancel);
        confirmBtn.addEventListener('click', confirm);
        overlay.addEventListener('mousedown', function (e) {
            if (e.target === overlay) cancel();
        });

        _onKeydown = function (e) {
            if (e.key === 'Escape') { e.preventDefault(); cancel(); return; }
            if (e.key !== 'Tab') return;
            var focusables = [cancelBtn, confirmBtn];
            var first = focusables[0];
            var last = focusables[focusables.length - 1];
            var active = document.activeElement;
            if (e.shiftKey && active === first) { e.preventDefault(); last.focus(); }
            else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
            else if (focusables.indexOf(active) === -1) { e.preventDefault(); first.focus(); }
        };
        document.addEventListener('keydown', _onKeydown, true);

        // KEEP IT ON holds focus: the forward act removes safety, so the safe answer
        // is the one Enter reaches (the a3-disable modal's rule, same reasoning).
        cancelBtn.focus();
    }

    if (typeof window !== 'undefined') {
        window.SecurityWarningModal = { open: open, closeForTests: _teardown };
    }
})();
