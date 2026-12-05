// js/components/settings-tabs/security-tab.js
//
// Security tab helpers and the live Settings "What still stops in bypass mode"
// surface (Settings -> Behaviour & permissions, desktop + phone).
//
// Disciplined austerity: rose/warning appears only where protection is removed
// or a safety list failed to load; locked/bypass rows render with a lock glyph
// and "Always on" rather than a disabled switch. createElement throughout
// (sec-9: no structural innerHTML; line-count ceiling in test_security_tab.js).

(function () {
    'use strict';

    var CONFIG_URL = '/api/engine-rebuild/a3-config';
    var INTERACTION_URL = '/api/engine-rebuild/security-interaction';

    // The floor, rendered as it is: not switchable, by design, in every mode.
    // Sourced from the confinement floor's own documented surfaces (ADR-058; census
    // B3/B7/A5). These are DESCRIPTIONS of code that already exists -- if a row here
    // ever stops being true, the row is the bug.
    var LOCKED_ROWS = [
        {
            label: 'Secrets, system folders, and internal network addresses',
            body: 'Credential files, operating-system folders, and requests aimed at '
                + 'your own machine or private network are refused outright, in every '
                + 'mode. That covers .env files and your SSH and cloud keys. There is '
                + 'no switch for these and there will not be one.'
        },
        {
            label: 'Catastrophic actions are refused',
            body: 'Actions that would wipe a critical folder or system path are refused '
                + 'in every mode. Where the safety check cannot rule such a delete out, it is '
                + 'refused in bypass mode; asks first in the other modes. This is the backstop '
                + 'underneath every other setting on this page.'
        }
    ];

    // Rider-13 assist inventory (5 shipped, unswitchable protections; ADR-072).
    // Each `source` is pinned on disk by test_security_tab.js; revisit if
    // confinement/ adds a new user-disclosable floor module.
    var ASSIST_ROWS = [
        {
            label: 'Web page fetching',
            source: 'egress.py',
            // webfinish H6: the allowlist is not the whole network story -- say so.
            body: 'Limits which sites the assistant may fetch pages from. '
                + 'The site allowlist covers the AI\'s web tools. Shell commands can '
                + 'still reach the network: in the manual modes a shell command asks '
                + 'first unless it is a read-only command; in auto and bypass it runs.'
        },
        {
            label: 'Reaching outside your project',
            source: 'reach.py',
            body: 'Asks before the assistant touches anything outside your project folder.'
        },
        {
            label: 'API keys hidden from commands',
            source: 'child_env.py',
            body: 'Keeps your API keys out of the environment of commands the assistant runs.'
        },
        {
            label: 'File copies before changes',
            source: 'shadow_snapshot.py',
            body: 'Keeps a copy of a file before HyperRelay changes or deletes it, so '
                + 'it can be put back. Files removed by a shell command are not covered.'
        },
        {
            label: 'Decision log',
            source: 'audit_log.py',
            body: 'Records every decision so you can look at it afterwards.'
        }
    ];

    function _el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text != null) node.textContent = text;
        return node;
    }

    function _section(title, glyphClass, glyphColor, blurb) {
        var wrap = _el('div', 'mt-8 border-t border-slate-700 pt-6');
        var h = _el('h3', 'text-lg font-bold text-white mb-2 flex items-center');
        var icon = _el('i', glyphClass + ' mr-2 ' + glyphColor);
        icon.setAttribute('aria-hidden', 'true');
        h.appendChild(icon);
        h.appendChild(_el('span', '', title));
        wrap.appendChild(h);
        if (blurb) wrap.appendChild(_el('p', 'text-xs text-gray-500 mb-3', blurb));
        return wrap;
    }

    function _lockedRow(label, bodyText) {
        // No switch element at all. A DISABLED checkbox would still read as "a
        // control that happens to be unavailable"; the absence of one reads as "this
        // is not yours to change", which is the truth.
        var row = _el('div',
            'flex items-start gap-3 rounded-lg border border-slate-700 bg-black/20 p-3 mb-2');
        row.setAttribute('data-security-locked-row', '1');
        var lock = _el('i', 'fa-solid fa-lock mt-0.5 text-slate-500');
        lock.setAttribute('aria-hidden', 'true');
        var col = _el('div', 'flex-1');
        var head = _el('div', 'flex items-center gap-2');
        head.appendChild(_el('div', 'text-sm font-semibold text-gray-200', label));
        head.appendChild(_el('span',
            'rounded-full bg-slate-700/60 px-2 py-0.5 text-[10px] font-semibold '
            + 'uppercase tracking-wide text-slate-300', 'Always on'));
        col.appendChild(head);
        col.appendChild(_el('div', 'text-xs text-gray-500 mt-1', bodyText));
        row.appendChild(lock);
        row.appendChild(col);
        return row;
    }

    function SecurityTab() {}

    SecurityTab.prototype.fetchState = function () {
        return fetch(CONFIG_URL).then(function (res) {
            if (!res || !res.ok) throw new Error('HTTP ' + (res && res.status));
            return res.json();
        }).catch(function (e) {
            console.error('[SecurityTab] config fetch failed:', e);
            return null;
        });
    };

    // Report that a human is here (rider 15(b)). Fire-and-forget: a failure means the
    // next safety write gets STAGED rather than applied, which is the safe direction.
    SecurityTab.prototype.reportInteraction = function () {
        return fetch(INTERACTION_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: '{}'
        }).catch(function () { return null; });
    };

    SecurityTab.prototype.postConfig = function (payload) {
        return fetch(CONFIG_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        }).then(function (res) {
            return res.json().then(function (body) {
                return { status: res.status, body: body };
            });
        }).catch(function (e) {
            return { status: 0, body: { error: e.message } };
        });
    };

    SecurityTab.prototype.render = function (mountEl) {
        if (!mountEl) return Promise.resolve();
        this._mount = mountEl;
        this.reportInteraction();
        return this._paint();
    };

    // What a failed write says. Mirrors the sibling alert's wording deliberately:
    // one vocabulary for "the server did not take it", wherever the user meets it.
    var COMMIT_FAILED_TEXT = 'That did not go through. Your setting has not been '
        + 'changed. Check your connection, then try again.';

    // What a STAGED (202) write says. The one response path that used to revert the
    // switch in complete silence: staged is not failed, so COMMIT_FAILED_TEXT would be
    // wrong, but saying nothing leaves a snap-back that reads exactly like a mis-click.
    // The user's change is real and pending a check they can see the result of; the
    // security alert takes it from here.
    var COMMIT_STAGED_TEXT = 'Not applied yet. HyperRelay is checking that this '
        + 'change came from you.';

    SecurityTab.prototype._paint = function () {
        var self = this;
        var root = this._mount;
        return this.fetchState().then(function (state) {
            self._state = state;
            root.textContent = '';
            var page = _el('div', 'space-y-1');

            page.appendChild(self._intro());
            page.appendChild(self._overseerSection());
            page.appendChild(self._advancedSection(state));
            page.appendChild(self._assistsSection());
            page.appendChild(self._lockedSection());
            page.appendChild(self._bypassSection(state));
            if (typeof window !== 'undefined' && window.HRAutoModeCopy && window.HRAutoModeCopy.renderSecuritySection) {
                page.appendChild(window.HRAutoModeCopy.renderSecuritySection());
            }
            page.appendChild(self._lockdownAnchor());
            root.appendChild(page);

            // The relocated A3 widget, mounted verbatim -- same class, same route,
            // same behaviour it had in the Models tab. The relocation is a move, not
            // a rewrite, which is why its own tests pass unchanged.
            var mount = document.getElementById('a3-overseer-mount');
            if (mount && typeof window !== 'undefined' && window.A3OverseerSettings) {
                new window.A3OverseerSettings().render(mount);
            }

            // A repaint rebuilds the live region, and a live region that arrives
            // WITH content is not reliably announced -- the region has to exist
            // first and then change. So an announcement queued by a successful
            // write is written on the next tick, after this paint has landed.
            var queued = self._queued;
            self._queued = '';
            if (queued) setTimeout(function () { self._announce(queued, false); }, 0);
        });
    };

    // The one place this tab tells the user how something turned out. Visible AND
    // polite-live: before this, a toggle result and a failed write were both silent
    // to assistive tech, and a failed write was silent to everyone.
    SecurityTab.prototype._announce = function (message, failed) {
        var live = this._live;
        if (!live) return;
        live.className = 'text-xs mt-2 ' + (failed ? 'text-rose-300' : 'text-gray-500');
        live.textContent = message;
    };

    SecurityTab.prototype._intro = function () {
        var wrap = _el('div', 'mb-2');
        wrap.appendChild(_el('h3',
            'text-lg font-bold text-white mb-2 flex items-center', 'Security'));
        wrap.appendChild(_el('p', 'text-xs text-gray-500',
            'What protects you while the assistant works, and how much of it you can '
            + 'change. Only you can change these settings. If the assistant tries, '
            + 'HyperRelay refuses and writes it down.'));
        return wrap;
    };

    SecurityTab.prototype._overseerSection = function () {
        // R3 register pass, tightened at R4b. The old blurb ran three clauses deep and
        // repeated, twelve words apart, a caution rule it had already stated -- and the
        // widget mounted directly below opened by saying the same thing a third time.
        // Three short declaratives, once each. The heading is the feature's ONE name
        // (register lock 1): the Overseer, not "the guardrail overseer" here and "the
        // overseer" four lines down.
        var s = _section('Overseer', 'fa-solid fa-user-shield', 'text-green-400',
            'A second model reads risky actions before they run and stops the ones '
            + 'that look wrong. It can only add a pause, never remove one. On by '
            + 'default.');
        var mount = _el('div', '');
        mount.setAttribute('id', 'a3-overseer-mount');
        s.appendChild(mount);
        return s;
    };

    // ---- Advanced: the generated per-class group ---------------------------

    SecurityTab.prototype._advancedSection = function (state) {
        var self = this;
        // THE HEADER THE COLD READ CAUGHT, and the reason one string changed instead
        // of five. "What gets reviewed" is a NOUN question, so every verb-first label
        // below it read as a wrong answer -- "What gets reviewed? Runs commands or
        // code." Under "Reasons an action gets reviewed" the identical labels parse as
        // list items. The defect was invisible to every reader of the strings extract
        // because the extract omitted all section chrome: a label's grammar is only
        // wrong RELATIVE TO WHAT SITS ABOVE IT.
        var s = _section('Reasons an action gets reviewed', 'fa-solid fa-list-check',
            'text-zinc-300', null);

        var rows = (state && state.review_classes) || [];
        var toggle = _el('button',
            'flex w-full items-center justify-between rounded-lg border border-slate-700 '
            + 'bg-black/20 p-3 text-left transition-all hover:border-slate-500');
        toggle.type = 'button';
        toggle.setAttribute('data-security-advanced-toggle', '1');
        toggle.setAttribute('aria-expanded', 'false');
        toggle.setAttribute('aria-controls', 'security-advanced-group');
        var tcol = _el('div', '');
        // REASONS, NOT KINDS (e2-s1 R3). The pre-R3 heading -- "choose which kinds of
        // action get reviewed" -- taught a filter model the engine does not have, and
        // under that model the control is genuinely absurd: switching off one kind
        // appears to do nothing, because the action is still reviewed for a reason the
        // heading never mentioned. Naming the rows as REASONS makes the same behaviour
        // read as obvious rather than broken.
        //
        // R4b: the phrase moved UP to the section header, so this title drops it and
        // becomes just "Advanced" -- the same words 60 pixels apart is the duplication
        // that made this surface read as amateurish. The SUBTITLE stays, because it is
        // what teaches the model in the collapsed state; "Advanced" alone as a mild
        // skip-signal is protective here, since the defaults are all-on and a novice
        // has no business in this group.
        tcol.appendChild(_el('div', 'text-sm font-semibold text-gray-200', 'Advanced'));
        tcol.appendChild(_el('div', 'text-xs text-gray-500',
            'All on by default. Each switch is one reason. An action keeps being '
            + 'reviewed while any of its reasons is still on.'));
        var chevron = _el('i', 'fa-solid fa-chevron-down text-gray-500');
        chevron.setAttribute('aria-hidden', 'true');
        toggle.appendChild(tcol);
        toggle.appendChild(chevron);

        var live = _el('div', 'text-xs mt-2 text-gray-500');
        live.setAttribute('data-security-live', '1');
        live.setAttribute('role', 'status');
        live.setAttribute('aria-live', 'polite');
        this._live = live;

        var group = _el('div', 'mt-2 space-y-2');
        group.setAttribute('id', 'security-advanced-group');
        group.setAttribute('data-security-advanced-group', '1');
        // Collapsed by default: this is a power-user surface, and defaults are all-on,
        // so the common case needs nothing from it.
        group.style.display = 'none';

        // The frame the rows are read through, SERVED rather than written here (R3).
        // Same no-drift reason as the footnote and the disclaimer: a safety string
        // with two homes drifts, and the copy that drifts is the copy nobody is
        // looking at. So there is deliberately NO frontend fallback -- an unserved
        // intro paints nothing, which is visible, rather than a stale sentence, which
        // is not. It leads the group because it frames every row below it.
        var introText = (state && state.advanced_group_intro) || '';
        if (introText) {
            var intro = _el('p',
                'rounded-lg border border-slate-700 bg-black/20 p-3 text-xs '
                + 'text-gray-400', introText);
            intro.setAttribute('data-security-advanced-intro', '1');
            group.appendChild(intro);
        }

        rows.forEach(function (row) {
            group.appendChild(row.toggleable
                ? self._classToggleRow(row)
                : _lockedRow(row.label, row.description));
        });

        toggle.addEventListener('click', function () {
            var open = group.style.display !== 'none';
            group.style.display = open ? 'none' : '';
            toggle.setAttribute('aria-expanded', open ? 'false' : 'true');
            chevron.className = open
                ? 'fa-solid fa-chevron-down text-gray-500'
                : 'fa-solid fa-chevron-up text-gray-500';
        });

        s.appendChild(toggle);
        s.appendChild(live);
        s.appendChild(group);
        return s;
    };

    SecurityTab.prototype._classToggleRow = function (row) {
        var self = this;
        var wrap = _el('div',
            'flex items-start justify-between gap-3 rounded-lg border border-slate-700 '
            + 'bg-black/20 p-3');
        // R4: a row is a toggle GROUP, keyed by its group id. For every switch but one
        // the id IS the single marker it governs; the command family is the one that
        // made the distinction necessary, and pretending otherwise would put a marker
        // id on a control that governs four of them.
        wrap.setAttribute('data-security-class-row', row.group_id);
        var col = _el('div', 'flex-1');
        col.appendChild(_el('div', 'text-sm font-semibold text-gray-200', row.label));
        col.appendChild(_el('div', 'text-xs text-gray-500 mt-1', row.description));

        var status = _el('div', 'text-xs mt-1 ' + (row.enabled ? 'text-gray-600' : 'text-rose-400'));
        status.setAttribute('data-security-class-status', '1');
        // Mixed groups paint indeterminate; one native click restores the full group.
        if (row.mixed) {
            status.textContent =
                'Partly off from an earlier setting -- switching it once turns all of it back on.';
        } else {
            status.textContent = row.enabled
                ? ''
                : 'Switched off -- this no longer counts as a reason for review.';
        }

        var cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.className = 'w-4 h-4 mt-1';
        cb.checked = !!row.enabled;
        // Indeterminate is a PAINT state, not a value: the box reads neither ticked
        // nor cleared, which is the only honest rendering of "some of this switch is
        // off". Toggling from here normalises in whichever direction the user picks.
        cb.indeterminate = !!row.mixed;
        cb.setAttribute('data-security-class-toggle', row.group_id);
        // "Review reason: <label>" rather than "Review <label>": the labels are reason
        // phrases, and "Review Runs commands or code" is not a sentence.
        cb.setAttribute('aria-label', 'Review reason: ' + row.label);
        cb.addEventListener('change', function () { self._onClassToggle(cb, row); });

        col.appendChild(status);
        wrap.appendChild(col);
        wrap.appendChild(cb);
        return wrap;
    };

    SecurityTab.prototype._onClassToggle = function (cb, row) {
        var self = this;
        var current = ((this._state && this._state.disabled_classes) || []).slice();
        // THE GROUP WRITE, and the reason the members travel in the payload. A switch
        // owns a SET of markers; off writes their union into the flat denylist, on
        // removes them. The frontend never decides WHICH markers a switch owns -- that
        // is the server's roster, arriving with the row, for the same reason the rows
        // themselves are generated: a hand-kept membership list here would silently
        // desync from the registry the day either changed.
        var members = row.markers || [];
        var inGroup = function (m) { return members.indexOf(m) !== -1; };
        if (cb.checked) {
            // Switching review back ON adds a protection -- no warning gate. From the
            // indeterminate state this normalises the whole group on.
            var next = current.filter(function (m) { return !inGroup(m); });
            this._commit(next, cb, true, row.label + ' -- switched back on.');
            return;
        }
        var modal = (typeof window !== 'undefined') && window.SecurityWarningModal;
        if (!modal || typeof modal.open !== 'function') {
            // No gate available -> the safe outcome is to NOT remove the protection,
            // rather than removing it with no warning shown.
            cb.checked = true;
            return;
        }
        modal.open({
            // The label is a CLAUSE ("HyperRelay can't tell which files it touches"),
            // so it is quoted -- unquoted, the title stops being a sentence. The
            // computed consequence line quotes on the same rule, for the same reason.
            title: 'Switch off the reason "' + row.label + '"?',
            whyYouMight: row.why_you_might,
            dangers: row.dangers,
            whatYouLose: row.what_you_lose,
            // The one part of this modal computed rather than written: this action's
            // OTHER reasons that remain switched ON, as of the payload this paint
            // fetched. Passed straight through -- the tab cannot compose it, because
            // only the server can see the denylist it is joined against.
            consequence: row.consequence,
            footnote: self._footnote(),
            disclaimer: self._disclaimer(),
            confirmLabel: 'Switch this reason off',
            cancelLabel: 'Keep this reason on',
            onConfirm: function () {
                var next = current.slice();
                members.forEach(function (m) {
                    if (next.indexOf(m) === -1) next.push(m);
                });
                self._commit(next, cb, false, row.label + ' -- switched off.');
            },
            onCancel: function () {
                // Cancelling restores what the SERVER still holds, which for a partly
                // off group is the indeterminate paint rather than a plain tick.
                cb.checked = true;
                cb.indeterminate = !!row.mixed;
            }
        });
    };

    SecurityTab.prototype._commit = function (nextDisabled, cb, restoreTo, announcement) {
        var self = this;
        // Report human presence right before the write (not only at paint), chained
        // so it lands before postConfig; a failed report still allows STAGED flow.
        return this.reportInteraction().then(function () {
            return self.postConfig({ disabled_classes: nextDisabled });
        }).then(function (res) {
            if (res.status === 200) {
                // Queued rather than said now: the repaint is about to replace the
                // region this would be written into.
                self._queued = announcement || '';
                self._paint();
                return;
            }
            // 202 means the write was STAGED, not applied -- the security alert takes
            // it from here. Anything else FAILED. Either way the switch has NOT
            // changed server-side, so the control must not pretend otherwise.
            cb.checked = restoreTo ? false : true;
            if (res.status === 202) {
                if (typeof window !== 'undefined' && window.SecurityAlert) {
                    window.SecurityAlert.checkNow();
                }
                self._announce(COMMIT_STAGED_TEXT, false);
                return;
            }
            // A 500, a 400, or postConfig's catch ({status: 0} -- the browser never
            // reached the server). The revert above was always right; the SILENCE
            // was the defect. An unexplained snap-back is indistinguishable from a
            // mis-click, and a user who reads it as one tries again, or worse,
            // believes the switch took.
            // permsafe-B R2: a refused save (409) says why in its own words.
            self._announce(window.hrSaveRefusalOf(res.status, res.body, COMMIT_FAILED_TEXT), true);
        });
    };

    SecurityTab.prototype._footnote = function () {
        // NO FALLBACK, by decision (R3). This used to carry a frontend copy of the
        // footnote, and R3 rewrote the served one -- so the fallback instantly became
        // a second, wrong version of a safety string, teaching the retired kind model
        // to whoever happened to hit it. That is the precise drift the server-side
        // sourcing exists to prevent, so the duplicate is gone rather than updated.
        // Unreachable in practice anyway: the rows and this string arrive in the same
        // payload, so a fetch that lost one has no toggle left to open a modal with.
        return (this._state && this._state.sub_toggle_footnote) || '';
    };

    SecurityTab.prototype._disclaimer = function () {
        return (this._state && this._state.liability_disclaimer)
            || 'You are choosing to reduce a protection. HyperRelay\'s developers are '
            + 'not responsible for any loss or damage arising from use of the app, and '
            + 'that goes double once safety restrictions are switched off.';
    };

    // ---- Assists + locked rows + the lockdown anchor -----------------------

    // PLACEMENT, stated so a later edit does not undo it: this section sits between
    // the reason switches and "Always on", so the page reads monotonically by how much
    // control the user has -- what you can change, then what is running but not yet
    // switchable, then what can never be switched.
    SecurityTab.prototype._assistsSection = function () {
        var s = _section('On, but not yet switchable', 'fa-solid fa-toolbox',
            'text-zinc-300',
            'These protections are running now. The switches for them have not been '
            + 'built yet, so there is nothing here to change. They are listed so the '
            + 'page shows everything that protects you, not only the parts you can '
            + 'change.');
        ASSIST_ROWS.forEach(function (assist) {
            var row = _el('div',
                'flex items-start justify-between gap-3 rounded-lg border border-slate-800 '
                + 'bg-black/10 p-3 mb-2 opacity-60');
            row.setAttribute('data-security-assist-row', '1');
            var col = _el('div', 'flex-1');
            col.appendChild(_el('div', 'text-sm font-semibold text-gray-300', assist.label));
            col.appendChild(_el('div', 'text-xs text-gray-500 mt-1', assist.body));
            col.appendChild(_el('div', 'text-xs text-gray-600 mt-1',
                'Running now. Its switch has not been built yet.'));
            var cb = document.createElement('input');
            cb.type = 'checkbox';
            cb.className = 'w-4 h-4 mt-1';
            cb.checked = true;
            cb.disabled = true;
            // "(on, no switch yet)" rather than "(not yet available)": the protection
            // IS available and running; only its control is missing. The old name told
            // a screen-reader user the opposite of the truth.
            cb.setAttribute('aria-label', assist.label + ' (on, no switch yet)');
            row.appendChild(col);
            row.appendChild(cb);
            s.appendChild(row);
        });
        return s;
    };

    SecurityTab.prototype._lockedSection = function () {
        var s = _section('Always on', 'fa-solid fa-lock', 'text-slate-400',
            'These cannot be switched off, in any mode. Every other setting on this '
            + 'page sits on top of them.');
        LOCKED_ROWS.forEach(function (row) {
            s.appendChild(_lockedRow(row.label, row.body));
        });
        return s;
    };

    var BYPASS_LOAD_ERR = 'The bypass wall list could not load from the server. Check your connection and reopen Settings.';

    function _validBypassWalls(state) {
        var raw = state && Array.isArray(state.bypass_walls) ? state.bypass_walls : [];
        return raw.filter(function (wall) {
            if (!wall || typeof wall !== 'object' || Array.isArray(wall)) return false;
            return typeof wall.label === 'string' && wall.label.trim().length > 0;
        });
    }

    function _stripBarePadding(container) {
        if (container && container.style) container.style.padding = '0';
        var hostRow = container && container.parentNode;
        if (hostRow && hostRow.style && hostRow.getAttribute && hostRow.getAttribute('data-setting-bare') === '1') {
            hostRow.style.padding = '0';
            hostRow.style.display = 'block';
        }
    }

    function _catalogWallRow(wall, withDivider) {
        var row = _el('div', 'hr-setting-row');
        row.setAttribute('data-security-bypass-wall', wall.id || '');
        if (withDivider && row.style) row.style.borderTop = 'var(--set-hair)';
        var copy = _el('div', 'hr-setting-copy');
        var line = _el('div', 'hr-setting-label-line');
        line.appendChild(_el('div', 'hr-setting-label', wall.label));
        copy.appendChild(line);
        if (wall.description) copy.appendChild(_el('div', 'hr-setting-help', wall.description));
        row.appendChild(copy);
        var ctrl = _el('div', 'hr-setting-control');
        var lock = _el('i', 'ri-lock-line');
        lock.setAttribute('aria-hidden', 'true');
        ctrl.appendChild(lock);
        ctrl.appendChild(_el('span', 'hr-setting-pill', 'Always on'));
        row.appendChild(ctrl);
        return row;
    }

    function _renderBypassWalls(container, state) {
        while (container.firstChild) container.removeChild(container.firstChild);
        _stripBarePadding(container);
        var wrap = _el('div', '');
        wrap.setAttribute('data-security-bypass-walls', '1');
        var walls = _validBypassWalls(state);
        if (!walls.length) {
            var errRow = _el('div', 'hr-setting-row');
            if (errRow.style) { errRow.style.display = 'block'; errRow.style.minHeight = '0'; }
            var err = _el('div', 'hr-setting-error');
            err.setAttribute('data-security-bypass-error', '1');
            err.setAttribute('role', 'alert');
            if (err.style) err.style.marginTop = '0';
            var icon = _el('i', 'ri-error-warning-line');
            icon.setAttribute('aria-hidden', 'true');
            err.appendChild(icon);
            err.appendChild(_el('span', '', BYPASS_LOAD_ERR));
            errRow.appendChild(err);
            wrap.appendChild(errRow);
            container.appendChild(wrap);
            return wrap;
        }
        walls.forEach(function (wall, idx) {
            wrap.appendChild(_catalogWallRow(wall, idx > 0));
        });
        if (state && typeof state.bypass_honest_limit === 'string' && state.bypass_honest_limit.trim()) {
            var limitRow = _el('div', 'hr-setting-row');
            limitRow.setAttribute('data-security-bypass-limit', '1');
            if (limitRow.style) {
                limitRow.style.display = 'block';
                limitRow.style.minHeight = '0';
                limitRow.style.borderTop = 'var(--set-hair)';
            }
            var limitTitle = _el('div', 'hr-setting-why', 'Limits of these checks');
            if (limitTitle.style) { limitTitle.style.marginTop = '0'; limitTitle.style.fontWeight = '500'; }
            limitRow.appendChild(limitTitle);
            limitRow.appendChild(_el('div', 'hr-setting-help', state.bypass_honest_limit));
            wrap.appendChild(limitRow);
        }
        container.appendChild(wrap);
        return wrap;
    }

    function _mountBypassWalls(container) {
        if (!container) return Promise.resolve();
        if (typeof window !== 'undefined' && window.HRAutoModeCopy && window.HRAutoModeCopy.mountInBehaviourSettings) {
            window.HRAutoModeCopy.mountInBehaviourSettings(container);
        }
        while (container.firstChild) container.removeChild(container.firstChild);
        _stripBarePadding(container);
        var loading = _el('div', '');
        loading.setAttribute('data-security-bypass-walls', '1');
        var loadRow = _el('div', 'hr-setting-row');
        if (loadRow.style) { loadRow.style.display = 'block'; loadRow.style.minHeight = '0'; }
        var msg = _el('div', 'hr-setting-help', 'Loading bypass walls...');
        msg.setAttribute('data-security-bypass-loading', '1');
        if (msg.style) msg.style.marginTop = '0';
        loadRow.appendChild(msg);
        loading.appendChild(loadRow);
        container.appendChild(loading);
        return fetch(CONFIG_URL, { cache: 'no-store' })
            .then(function (r) { return r && r.ok ? r.json() : null; })
            .then(function (state) {
                if (container.isConnected === false) return null;
                return _renderBypassWalls(container, state);
            })
            .catch(function () {
                if (container.isConnected === false) return null;
                return _renderBypassWalls(container, null);
            });
    }

    SecurityTab.prototype._bypassSection = function (state) {
        var s = _section('What still stops in bypass mode', 'fa-solid fa-shield-halved',
            'text-slate-400', (state && state.bypass_honest_limit) || null);
        s.setAttribute('data-security-bypass-walls', '1');
        var walls = _validBypassWalls(state);
        if (!walls.length) {
            var err = _el('p',
                'rounded-lg border border-slate-700 bg-black/20 p-3 text-xs text-rose-300',
                BYPASS_LOAD_ERR);
            err.setAttribute('data-security-bypass-error', '1');
            s.appendChild(err);
            return s;
        }
        walls.forEach(function (wall) {
            var r = _lockedRow(wall.label, wall.description);
            r.setAttribute('data-security-bypass-wall', wall.id || '');
            s.appendChild(r);
        });
        return s;
    };

    SecurityTab.prototype._lockdownAnchor = function () {
        var anchor = _el('div', '');
        anchor.setAttribute('id', 'security-lockdown-slot');
        return anchor;
    };

    if (typeof window !== 'undefined') {
        SecurityTab.renderBypassWalls = _renderBypassWalls;
        SecurityTab.mountBypassWalls = _mountBypassWalls;
        window.SecurityTab = SecurityTab;
        window.SettingsSurfaces = window.SettingsSurfaces || {};
        window.SettingsSurfaces['behaviour.bypass-walls'] = _mountBypassWalls;
        window.renderSecurityTab = function () {
            var container = document.getElementById('settings-tab-content');
            if (!container) return Promise.resolve();
            return new SecurityTab().render(container);
        };
    }
})();
