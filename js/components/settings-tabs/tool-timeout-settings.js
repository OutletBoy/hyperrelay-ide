// js/components/settings-tabs/tool-timeout-settings.js
// The user's ceilings. Reads and writes /api/engine-rebuild/tool-timeouts.
//
// Every row answers three questions the old hardcoded constants could not: how
// long is this allowed to take, is that our choice or yours, and how do I change
// it. The server decides which ceilings exist and what they are called (the
// registry in timeout_config.py); this control renders only what the server
// returns, so a new entry appears here with no frontend change.
//
// TIERS. Tier 1 is the set that stops real work mid-run, so it renders open.
// Tier 2 is behavior-visible but rarely the thing blocking you, so it sits
// behind a disclosure. Both are the same row shape. Ceilings the server does not
// return are internal liveness probes, deliberately not offered: raising one
// only makes a dead endpoint take longer to be reported as dead.
//
// NO LIMIT IS A SEPARATE CONTROL, never a number you can type. There is no value
// of the seconds field that means unbounded, so a mistyped ceiling can never
// silently become a run that never ends. The section states in plain words what
// removing a limit means and what the escape is.
//
// COPY RULE: no em dash in any string in this file. Sentences must survive
// losing every mark, because punctuation is the first thing to disappear at
// small sizes and reduced vision. Same discipline as the approval surface
// (tests/test_approval_steer_vocabulary.js group 7); enforced for this file by
// tests/sprint_timeouts/test_timeout_settings_copy.js.

class ToolTimeoutSettings {
    async fetch() {
        try {
            const res = await fetch('/api/engine-rebuild/tool-timeouts');
            if (!res.ok) throw new Error('HTTP ' + res.status);
            return await res.json();
        } catch (e) {
            console.error('[ToolTimeouts] fetch error:', e);
            return { timeouts: [] };
        }
    }

    async post(body) {
        try {
            const res = await fetch('/api/engine-rebuild/tool-timeouts', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            });
            return { status: res.status, body: await res.json() };
        } catch (e) {
            return { status: 0, body: { error: e.message } };
        }
    }

    async render(mountEl) {
        if (!mountEl) return;
        this._mount = mountEl;
        await this._paint();
    }

    // Rebuilt via createElement into the already-constructed mount (section 9:
    // dynamic data-driven content only, no structural innerHTML).
    async _paint() {
        const state = await this.fetch();
        const rows = state.timeouts || [];
        const root = this._mount;
        root.innerHTML = '';

        if (!rows.length) {
            const err = document.createElement('div');
            err.className = 'text-xs text-gray-500';
            err.textContent = 'Timeout settings are unavailable right now. '
                + 'The shipped defaults are still in effect.';
            root.appendChild(err);
            return;
        }

        const tier1 = rows.filter((r) => r.tier === 1);
        const tier2 = rows.filter((r) => r.tier !== 1);

        for (const row of tier1) root.appendChild(this._row(row));

        if (tier2.length) {
            const details = document.createElement('details');
            details.className = 'mt-3 bg-black/20 border border-slate-700 rounded-lg p-3';
            const summary = document.createElement('summary');
            summary.className = 'text-sm font-semibold text-gray-300 cursor-pointer';
            summary.textContent = 'More timeouts (' + tier2.length + ')';
            details.appendChild(summary);
            const note = document.createElement('div');
            note.className = 'text-xs text-gray-500 mt-1 mb-3';
            note.textContent = 'These affect how long HyperRelay waits on models, '
                + 'searches, and page fetches. They rarely block work, so they live here.';
            details.appendChild(note);
            for (const row of tier2) details.appendChild(this._row(row));
            root.appendChild(details);
        }

        root.appendChild(this._unboundedNote());
    }

    // One ceiling. The value, whose choice it is, and the two ways to change it.
    _row(row) {
        const wrap = document.createElement('div');
        wrap.className = 'bg-black/20 border border-slate-700 rounded-lg p-3 mb-2';

        const title = document.createElement('div');
        title.className = 'text-sm font-semibold text-gray-200';
        title.textContent = row.label;
        wrap.appendChild(title);

        const help = document.createElement('div');
        help.className = 'text-xs text-gray-500 mt-1 mb-2';
        help.textContent = row.help_text;
        wrap.appendChild(help);

        const controls = document.createElement('div');
        controls.className = 'flex items-center gap-3 flex-wrap';

        const num = document.createElement('input');
        num.type = 'number';
        num.min = '1';
        num.step = '1';
        num.className = 'w-28 bg-[#1e1e1e] border border-[#3f3f46] rounded px-3 py-2 '
            + 'text-gray-300 focus:outline-none focus:border-zinc-500';
        // An unbounded row has no number to show. Keeping the shipped default in
        // the disabled box would read as the value in force, which it is not.
        num.value = row.no_limit ? '' : String(row.seconds);
        num.disabled = !!row.no_limit;
        num.setAttribute('aria-label', row.label + ' in seconds');
        num.addEventListener('change', async () => {
            const v = Number(num.value);
            if (!Number.isFinite(v) || v <= 0) { await this._paint(); return; }
            await this.post({ key: row.key, seconds: v });
            await this._paint();
        });
        controls.appendChild(num);

        const unit = document.createElement('span');
        unit.className = 'text-xs text-gray-500';
        unit.textContent = 'seconds';
        controls.appendChild(unit);

        // The deliberate control. Not a value of the field beside it.
        const noLimitLabel = document.createElement('label');
        noLimitLabel.className = 'flex items-center gap-2 text-xs text-gray-400 cursor-pointer';
        const noLimit = document.createElement('input');
        noLimit.type = 'checkbox';
        noLimit.className = 'w-4 h-4';
        noLimit.checked = !!row.no_limit;
        noLimit.addEventListener('change', async () => {
            if (noLimit.checked) {
                await this.post({ key: row.key, no_limit: true });
            } else {
                // Unchecking returns to the shipped default rather than to some
                // remembered earlier number. There is no stored previous value to
                // restore, and inventing one would be a guess presented as a memory.
                await this.post({ key: row.key, reset: true });
            }
            await this._paint();
        });
        noLimitLabel.appendChild(noLimit);
        const noLimitText = document.createElement('span');
        noLimitText.textContent = 'No limit';
        noLimitLabel.appendChild(noLimitText);
        controls.appendChild(noLimitLabel);

        if (row.source === 'user') {
            const reset = document.createElement('button');
            reset.type = 'button';
            reset.className = 'text-xs text-zinc-300 hover:text-white underline';
            reset.textContent = 'Reset to default';
            reset.addEventListener('click', async () => {
                await this.post({ key: row.key, reset: true });
                await this._paint();
            });
            controls.appendChild(reset);
        }

        wrap.appendChild(controls);

        // Provenance. "180 seconds" alone does not tell you whether that is your
        // choice or ours, and the reset affordance is meaningless without it.
        const status = document.createElement('div');
        status.className = 'text-xs mt-2 ' + (row.source === 'user' ? 'text-zinc-300' : 'text-gray-500');
        if (row.no_limit) {
            status.textContent = 'Your setting. This one runs with no limit. '
                + 'The default is ' + row.default_seconds + ' seconds.';
        } else if (row.source === 'user') {
            status.textContent = 'Your setting. The default is '
                + row.default_seconds + ' seconds.';
        } else {
            status.textContent = 'Using the default of ' + row.default_seconds + ' seconds.';
        }
        wrap.appendChild(status);

        return wrap;
    }

    // What unbounded actually means, and the escape, in plain words. Stated once
    // for the section rather than repeated per row.
    _unboundedNote() {
        const note = document.createElement('div');
        note.className = 'text-xs text-gray-500 mt-4 border-t border-slate-800 pt-3';
        // The second sentence is the one that has to be exact. Stopping the
        // server frees HyperRelay; it does NOT stop a command that is already
        // running. Nothing here kills spawned children: subprocess.run only
        // terminates a child on ITS OWN timeout, which "No limit" removes, and
        // the server's request threads are daemons, so they die while the
        // process they started keeps going with no parent and nothing watching
        // it. Saying "or stop the server" as though that ends the run would
        // promise something the system does not perform, which is the same
        // defect class as a confirmation offering a delete the server never
        // makes. Say what actually happens instead.
        note.textContent =
            'About "No limit". A run with no limit keeps going until it finishes on '
            + 'its own. Nothing will interrupt it for you. Stopping HyperRelay frees '
            + 'the app but does not stop work already running: a command that has '
            + 'started keeps going, and ending it means finding the process yourself '
            + 'in your system task manager. Use it when you know a job is long and '
            + 'you would rather wait than have it cut off partway.';
        return note;
    }
}

window.ToolTimeoutSettings = ToolTimeoutSettings;
