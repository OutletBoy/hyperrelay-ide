// js/components/settings-tabs/a3-overseer-settings.js
// ADR-057 A3 overseer settings widget (thin). Reads/writes
// /api/engine-rebuild/a3-config: an enable toggle + a reviewer-agent picker + an
// honest reviewed/unreviewed status readout. The server decides capability (which
// agents can be reviewers, which are below the trust floor); this control renders
// only what the server returns (section 14 honest-capability principle).
//
// Two rails mirror the backend invariants: (1) turning the overseer OFF requires the
// typed consent word the server discloses -- the agent cannot disable its own
// overseer, and the user disables it deliberately; (2) a local/keyless reviewer is
// shown as below-floor and keeps the status at 'unreviewed' (best-effort only).
//
// NOTE (scope): the full ADR-058 Settings -> Security tab (per-mode toggles, sentry
// STANDARD/STRICT sensitivity, bypass-grade consent MODAL) lands with the T1-e / A3
// wiring slice. This widget is the thin core toggle the plan scopes to the A3 core.

const A3_CONFIG_URL = '/api/engine-rebuild/a3-config';
const A3_INTERACTION_URL = '/api/engine-rebuild/security-interaction';
const A3_NOT_SAVED = 'That did not go through. Your overseer setting has not been changed.';

class A3OverseerSettings {
    /* The honest reviewed/unreviewed readout, one sentence per state. Shared
     * with Settings (settings-review-status.js) so the two never disagree.
     * tone: 'ok' (being reviewed), 'warn' (on but not really checking), 'off'. */
    static statusLine(state) {
        state = state || {};
        if (state.enabled && state.current_reviewer) {
            // A3-R2: the "Current LLM" reviewer. Honest copy: it keeps review isolation
            // (the reviewer never sees the conversation), but using the same model that
            // wrote the action is slightly weaker than an independent second model.
            // R3: the old line carried a parenthetical inside a parenthetical and ran
            // past fifty words to say three things. Three sentences, one each.
            return { tone: 'ok', text:
                'Status: reviewed. Your chat model is doing the reviewing. It sees '
                + 'only the action, never your conversation. A different model would '
                + 'check it more independently.' };
        }
        if (state.indicator === 'reviewed') {
            return { tone: 'ok', text: 'Status: actions are being reviewed.' };
        }
        if (state.enabled && state.below_floor) {
            return { tone: 'warn', text:
                'Status: unreviewed. Your reviewer runs on this machine, so '
                + 'HyperRelay does not count it as a real check. It still looks, but '
                + 'do not rely on it.' };
        }
        if (state.enabled && !state.reviewer_resolved && state.source === 'default') {
            // Default-ON with no usable reviewer: the Overseer is additive, so actions
            // PROCEED UNREVIEWED (they do not pause) -- honestly labeled, floor intact.
            return { tone: 'warn', text:
                'Status: unreviewed. No reviewer agent is available, so actions run '
                + 'without the extra review. The always-on protections below still '
                + 'apply.' };
        }
        if (state.enabled && !state.reviewer_resolved) {
            // Explicit opt-in with no usable reviewer: would-be unasked runs pause
            // (fail-safe).
            return { tone: 'warn', text:
                'Status: unreviewed. No usable reviewer is set, so actions that need '
                + 'review will pause until you choose one.' };
        }
        return { tone: 'off', text: 'Status: unreviewed. You switched the overseer off.' };
    }

    async fetch() {
        try {
            const res = await fetch(A3_CONFIG_URL);
            if (!res.ok) throw new Error('HTTP ' + res.status);
            return await res.json();
        } catch (e) {
            console.error('[A3Overseer] fetch error:', e);
            return {
                enabled: false, reviewer_agent_id: '', available_agents: [],
                indicator: 'unreviewed', below_floor: false, reviewer_resolved: false,
                source: 'default', auto_reviewer_agent_id: '', sensitivity: 'standard',
                fallback_reviewer_id: 'auto',
                disable_consent_word: 'disable overseer',
            };
        }
    }

    async post(body) {
        // e2-s1 R2 follow-up. Report presence BEFORE the write, and wait for it --
        // the same shape as security-tab.js _commit and security-alert.js _resolve,
        // for the same reason: a person who takes normal time over a control here is
        // still a person, and the interaction TTL is 120s. Every write this widget
        // makes goes through THIS method (reviewer, fallback reviewer, sensitivity,
        // enable, disable-with-consent -- five call sites, one route), so reporting
        // here covers all of them and no future call site can miss it.
        //
        // The report is awaited, not fired alongside: firing both races them and the
        // window becomes a coin flip. A failed report is swallowed deliberately --
        // the write then proceeds to the STAGED outcome, which is the safe direction,
        // exactly as the sibling paths do.
        try {
            await fetch(A3_INTERACTION_URL, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: '{}',
            });
        } catch (e) {
            /* presence unreported -> the write stages rather than applying. Safe. */
        }
        try {
            const res = await fetch(A3_CONFIG_URL, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            });
            return this._sayIfNotSaved({ status: res.status, body: await res.json() });
        } catch (e) {
            return this._sayIfNotSaved({ status: 0, body: { error: e.message } });
        }
    }

    // permsafe-B R2: every write this widget makes comes through post(), so a
    // write that did not land is announced here, once, with the server's own
    // sentence when it gave one (a refused save). 202 is STAGED, not failed:
    // the security alert speaks for it. The caller's _paint() then shows what
    // is really stored.
    _sayIfNotSaved(r) {
        if (r.status !== 202) {
            const said = window.hrSaveRefusalOf(r.status, r.body, A3_NOT_SAVED);
            if (said && typeof window.showToast === 'function') window.showToast(said, 'error');
        }
        return r;
    }

    async render(mountEl) {
        if (!mountEl) return;
        this._mount = mountEl;
        await this._paint();
    }

    // Rebuilds the controls via createElement into the already-constructed mount
    // (section 9: dynamic data-driven content, no structural innerHTML/template).
    async _paint() {
        const state = await this.fetch();
        this._state = state;
        const root = this._mount;
        root.innerHTML = '';

        // -- enable toggle -------------------------------------------------
        const enableWrap = document.createElement('div');
        enableWrap.className =
            'flex items-center justify-between bg-black/20 border border-slate-700 rounded-lg p-3 mb-3';
        const labelCol = document.createElement('div');
        const t = document.createElement('div');
        t.className = 'text-sm font-semibold text-gray-200';
        t.textContent = 'Enable overseer review';
        const sub = document.createElement('div');
        sub.className = 'text-xs text-gray-500';
        // R3 register pass. The section header directly above this already says what
        // the Overseer IS and that it only adds caution; repeating both here, 60
        // pixels down, is the duplication that made the surface read as amateurish.
        // What this line owes the reader is the one thing the header does not say:
        // WHICH actions it applies to.
        sub.textContent =
            'Applies to actions your mode would run without asking you.';
        labelCol.appendChild(t);
        labelCol.appendChild(sub);
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.className = 'w-4 h-4';
        cb.checked = !!state.enabled;
        cb.addEventListener('change', () => this._onToggle(cb));
        enableWrap.appendChild(labelCol);
        enableWrap.appendChild(cb);
        root.appendChild(enableWrap);

        // -- reviewer picker ----------------------------------------------
        const revWrap = document.createElement('div');
        revWrap.className = 'mb-2';
        const revLabel = document.createElement('label');
        revLabel.className = 'text-sm font-semibold text-gray-300 block mb-2';
        revLabel.textContent = 'Reviewer agent';
        const sel = document.createElement('select');
        sel.className =
            'w-full bg-[#1e1e1e] border border-[#3f3f46] rounded px-4 py-3 '
            + 'text-gray-300 focus:outline-none focus:border-zinc-400';
        // When no reviewer is chosen, the server auto-selects the first above-floor
        // agent (read-only -- never written to config). Show that pick as "(auto)" so
        // the user sees who is judging without a stored choice being implied.
        const autoId = (!state.reviewer_agent_id && state.auto_reviewer_agent_id)
            ? state.auto_reviewer_agent_id : '';
        const none = document.createElement('option');
        none.value = '';
        // ONE string for one thing (register lock 1). The two variants said the same
        // thing in two registers -- "auto (first above-floor agent)" leaks the trust-
        // floor jargon at a user who has no reason to know the phrase, and the empty
        // choice is the SAME choice whether or not an agent currently qualifies for
        // it. What differs is who gets picked today, which the "(auto)" suffix on the
        // agent list already shows.
        none.textContent = 'Automatic (the next agent that qualifies)';
        sel.appendChild(none);
        // A3-R2: "Current LLM" -- the reviewer follows whatever model the chat is using.
        // Listed ABOVE the per-agent entries; its value is the server-declared sentinel.
        const currentVal = state.current_reviewer_value || '__current__';
        const currentOpt = document.createElement('option');
        currentOpt.value = currentVal;
        currentOpt.textContent = 'Current LLM (follows the chat model)';
        sel.appendChild(currentOpt);
        for (const a of (state.available_agents || [])) {
            const opt = document.createElement('option');
            opt.value = a.agent_id;
            let text = a.display_name;
            if (a.below_floor) text += ' (local model -- weaker check)';
            if (a.agent_id === autoId) text += ' (auto)';
            opt.textContent = text;
            sel.appendChild(opt);
        }
        // Reflect the stored choice, or highlight the auto-selected agent when none is set.
        sel.value = state.reviewer_agent_id || autoId || '';
        sel.addEventListener('change', async () => {
            await this.post({ reviewer_agent_id: sel.value });
            await this._paint();
        });
        revWrap.appendChild(revLabel);
        revWrap.appendChild(sel);
        // A3-R3: if the chosen reviewer is ever unreachable, HyperRelay automatically
        // hands the review to the next qualified above-floor agent instead of pausing
        // the turn -- best-effort review by a stand-in, visibly noted on the card.
        const foNote = document.createElement('div');
        foNote.className = 'text-xs text-gray-500 mt-2';
        foNote.textContent =
            'If this reviewer cannot be reached, the next qualified agent does that '
            + 'one review instead. HyperRelay names which agent did it.';
        revWrap.appendChild(foNote);
        root.appendChild(revWrap);

        // -- fallback reviewer (ADR-064 dec 2) -----------------------------
        // Sits DIRECTLY BESIDE the reviewer picker. "Automatic (next qualified)" is the
        // default -- HyperRelay scans the roster for the next above-floor agent. Choosing a
        // specific agent pins the stand-in used when the primary is unreachable. Mirrors the
        // reviewer dropdown's population/persistence; agent-unwritable safety config.
        const fbWrap = document.createElement('div');
        fbWrap.className = 'mb-2 mt-3';
        const fbLabel = document.createElement('label');
        fbLabel.className = 'text-sm font-semibold text-gray-300 block mb-2';
        fbLabel.textContent = 'Fallback reviewer';
        const fbSel = document.createElement('select');
        fbSel.className =
            'w-full bg-[#1e1e1e] border border-[#3f3f46] rounded px-4 py-3 '
            + 'text-gray-300 focus:outline-none focus:border-zinc-400';
        const fbAuto = document.createElement('option');
        fbAuto.value = 'auto';
        // LA-ruled 2026-07-31: IDENTICAL text to the reviewer picker's empty choice
        // above (:137). The R3 register pass replaced this exact jargon there and its
        // reasoning applies verbatim here -- "above-floor" leaks trust-floor vocabulary
        // at a user who has no reason to know the phrase -- but the fix landed on the
        // wrong control and left the two dropdowns saying one thing in two registers.
        // Identical rather than merely plainer, because register lock 1 is ONE STRING
        // FOR ONE THING, and two phrasings for one meaning is what produced this pair.
        // The fallback-specific meaning already lives in the descriptions around it.
        fbAuto.textContent = 'Automatic (the next agent that qualifies)';
        fbSel.appendChild(fbAuto);
        for (const a of (state.available_agents || [])) {
            const opt = document.createElement('option');
            opt.value = a.agent_id;
            let text = a.display_name;
            if (a.below_floor) text += ' (local model -- weaker check)';
            opt.textContent = text;
            fbSel.appendChild(opt);
        }
        // Reflect the stored choice; anything but a known agent falls back to "auto".
        fbSel.value = (state.fallback_reviewer_id && state.fallback_reviewer_id !== 'auto')
            ? state.fallback_reviewer_id : 'auto';
        if (!fbSel.value) fbSel.value = 'auto';   // stored id no longer in the roster -> auto
        fbSel.addEventListener('change', async () => {
            // A consent-free reviewer-swap-class change (not a disable) -- no modal.
            await this.post({ fallback_reviewer_id: fbSel.value });
            await this._paint();
        });
        fbWrap.appendChild(fbLabel);
        fbWrap.appendChild(fbSel);
        const fbNote = document.createElement('div');
        fbNote.className = 'text-xs text-gray-500 mt-2';
        fbNote.textContent = (fbSel.value === 'auto')
            ? 'Automatic: the next qualified agent stands in when your reviewer is '
              + 'unreachable.'
            : 'This agent stands in when your reviewer is unreachable. If both are '
              + 'unreachable, HyperRelay falls back to the automatic pick.';
        fbWrap.appendChild(fbNote);
        root.appendChild(fbWrap);

        // -- review sensitivity (Standard / Strict; ADR-062) ---------------
        // Standard reviews only the inherent-risk marker band (commands, deletes, big
        // sweeps, config/executable writes); routine edits run consult-free, so the token
        // cost stays low. Strict reviews every auto-run. Server-persisted, agent-unwritable.
        const sensWrap = document.createElement('div');
        sensWrap.className = 'mb-2 mt-3';
        const sensLabel = document.createElement('label');
        sensLabel.className = 'text-sm font-semibold text-gray-300 block mb-2';
        sensLabel.textContent = 'Review sensitivity';
        const sensSel = document.createElement('select');
        sensSel.className =
            'w-full bg-[#1e1e1e] border border-[#3f3f46] rounded px-4 py-3 '
            + 'text-gray-300 focus:outline-none focus:border-zinc-400';
        const optStd = document.createElement('option');
        optStd.value = 'standard';
        optStd.textContent = 'Standard -- review only actions that carry a reason';
        const optStrict = document.createElement('option');
        optStrict.value = 'strict';
        optStrict.textContent =
            'Strict -- review every action that runs without asking you';
        sensSel.appendChild(optStd);
        sensSel.appendChild(optStrict);
        sensSel.value = (state.sensitivity === 'strict') ? 'strict' : 'standard';
        sensSel.addEventListener('change', async () => {
            // A consent-free reviewer-swap-class change (not a disable) -- no modal.
            await this.post({ sensitivity: sensSel.value });
            await this._paint();
        });
        sensWrap.appendChild(sensLabel);
        sensWrap.appendChild(sensSel);
        const sensNote = document.createElement('div');
        sensNote.className = 'text-xs text-gray-500 mt-2';
        // R3 register pass. The Standard note ran fifty words and closed by redefining
        // a word it had just used ('Here "reviewed" means...'), which is the shape of
        // a sentence apologising for the one before it. Say what is reviewed, say what
        // is not, stop.
        //
        // R4 CONSISTENCY RIDER, and it rides the merge because the merge made the old
        // string STALE rather than merely long. The Standard note hand-copied four of
        // the old eight reasons ("commands, deletes, wide changes, and writes to
        // settings or scripts") -- an enumeration of a roster that no longer exists,
        // and one no test could have caught drifting because nothing tied it to the
        // registry. It now POINTS AT THE SECTION BY NAME, so it cannot go stale again:
        // the reasons are wherever the section says they are.
        sensNote.textContent = (sensSel.value === 'strict')
            ? 'Every action that would run without asking you is reviewed, whether it '
              + 'carries a reason or not. Full coverage, at a token cost on every '
              + 'action.'
            : "Reviews any action that carries at least one of the reasons listed "
              + "under 'Reasons an action gets reviewed'. Routine edits carry none, "
              + 'so they run freely and cost no tokens.';
        sensWrap.appendChild(sensNote);
        // Bypass behaves differently: the reviewer DECIDES, so the run is never interrupted.
        const bypassNote = document.createElement('div');
        bypassNote.className = 'text-xs text-gray-500 mt-2';
        bypassNote.textContent =
            'In bypass mode the reviewer decides by itself: it lets an action run or '
            + 'refuses it, and records why. Other modes still ask you.';
        sensWrap.appendChild(bypassNote);
        root.appendChild(sensWrap);

        // -- status readout (honest reviewed/unreviewed) -------------------
        // The words live in statusLine() so Settings' Safety review says the same.
        const ind = document.createElement('div');
        const line = A3OverseerSettings.statusLine(state);
        ind.className = 'text-xs mt-2 ' + A3OverseerSettings.STATUS_TONE_CLASS[line.tone];
        ind.textContent = line.text;
        root.appendChild(ind);
    }

    async _onToggle(cb) {
        // Enabling needs no consent; disabling requires the typed phrase via a
        // bypass-grade modal (A3-R1 -- replaces the old browser prompt). The agent cannot
        // disable its own overseer; the user does so deliberately through the gate.
        if (cb.checked) {
            await this.post({ enabled: true });
            await this._paint();
            return;
        }
        const word = (this._state && this._state.disable_consent_word) || 'disable overseer';
        const modal = (typeof window !== 'undefined') && window.A3DisableModal;
        if (!modal || typeof modal.open !== 'function') {
            // Modal unavailable -> the safe outcome is to NOT disable (keep the overseer
            // on) rather than fall back to a weaker prompt.
            cb.checked = true;
            return;
        }
        modal.open({
            confirmWord: word,
            onConfirm: async () => {
                const r = await this.post({ enabled: false, consent: word });
                if (r.status !== 200) cb.checked = true;   // server refused -> restore toggle
                await this._paint();
            },
            onCancel: () => {
                cb.checked = true;   // nothing changed server-side; restore the visual toggle
            },
        });
    }
}

A3OverseerSettings.STATUS_TONE_CLASS = Object.freeze({
    ok: 'text-green-400', warn: 'text-rose-300', off: 'text-gray-500'
});

if (typeof window !== 'undefined') window.A3OverseerSettings = A3OverseerSettings;
