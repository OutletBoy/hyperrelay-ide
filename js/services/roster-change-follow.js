/*
 * roster-change-follow.js -- the chat's model picker follows roster add, edit,
 * and delete saves without a page reload (modeldefaults part a, 2026-11-22).
 *
 * Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
 *
 * Listens for document 'hyperrelay:roster_changed' (relayed from SSE by
 * external-stream-handler.js), coalesces bursts into one in-flight read plus at
 * most one follow-up read of GET /api/agents, ignores stale or replayed seq
 * numbers (resetting on 'hyperrelay:stream-reconnected'), clears the chat model
 * switcher cache, updates window._cachedAgents and #target-selector, shows a
 * polite inline notice near the picker (never a pop-up), retries once after 5 s
 * on failure while keeping the old list, and falls back to one re-read on
 * window focus when no event arrived.
 *
 * Classic script; loads right after roster-order-follow.js (index.html).
 */
(function () {
    'use strict';

    var KNOWN_CHANGES = { added: true, edited: true, deleted: true };
    var inFlight = null;
    var again = false;
    var lastSeq = 0;
    var retryTimer = null;
    var pendingEvents = [];
    var hadEventSinceBlur = false;
    var lastPickedSeat = '';

    var api = {
        retryMs: 5000,
        reload: function () { scheduleReload(false); }
    };
    window.RosterChangeFollow = api;

    function isRealSeatId(id) {
        return typeof id === 'string' && id.length > 0 && id.indexOf('__') !== 0;
    }

    function currentPickedSeat() {
        if (isRealSeatId(window.activeAgentId)) return window.activeAgentId;
        var sel = document.getElementById('target-selector');
        if (sel && isRealSeatId(sel.value)) return sel.value;
        return '';
    }

    function rememberPickedSeat() {
        var cur = currentPickedSeat();
        if (cur) lastPickedSeat = cur;
    }

    function ensureNoticeEl() {
        var existing = document.querySelector('[data-roster-notice]');
        if (existing) return existing;
        var sel = document.getElementById('target-selector');
        var host = (sel && sel.parentNode) || document.body;
        if (!host) return null;
        var note = document.createElement('span');
        note.className = 'hr-roster-notice';
        note.setAttribute('data-roster-notice', '1');
        note.setAttribute('role', 'status');
        note.setAttribute('aria-live', 'polite');
        note.hidden = true;
        note.style.fontSize = '12px';
        note.style.marginLeft = '6px';
        note.style.opacity = '0.9';
        if (sel && sel.parentNode) {
            if (sel.nextSibling) sel.parentNode.insertBefore(note, sel.nextSibling);
            else sel.parentNode.appendChild(note);
        } else {
            host.appendChild(note);
        }
        return note;
    }

    function showNotice(text) {
        var note = ensureNoticeEl();
        if (!note) return;
        note.textContent = text;
        note.hidden = false;
        note.removeAttribute('hidden');
    }

    function clearNotice() {
        var note = document.querySelector('[data-roster-notice]');
        if (!note) return;
        note.textContent = '';
        note.hidden = true;
        note.setAttribute('hidden', 'true');
    }

    function nameFor(seatId, agents, batch) {
        var i;
        for (i = 0; i < (agents || []).length; i++) {
            if (agents[i] && agents[i].id === seatId && agents[i].name) {
                return agents[i].name;
            }
        }
        for (i = (batch || []).length - 1; i >= 0; i--) {
            if (batch[i] && batch[i].seat === seatId && batch[i].name) {
                return batch[i].name;
            }
        }
        return seatId || 'This model';
    }

    function hasSeat(agents, seatId) {
        for (var i = 0; i < (agents || []).length; i++) {
            if (agents[i] && agents[i].id === seatId) return true;
        }
        return false;
    }

    function clearModelCaches(batch) {
        if (typeof window.clearChatModelListCache !== 'function') return;
        if (!batch || !batch.length) {
            window.clearChatModelListCache();
            return;
        }
        var seen = {};
        var clearedAny = false;
        for (var i = 0; i < batch.length; i++) {
            var sid = batch[i] && batch[i].seat;
            if (sid && !seen[sid]) {
                seen[sid] = true;
                window.clearChatModelListCache(sid);
                clearedAny = true;
            }
        }
        if (!clearedAny) window.clearChatModelListCache();
    }

    function applyFreshAgents(agents, batch, prevAgents, pickedBefore) {
        var pickedRemoved = isRealSeatId(pickedBefore) && !hasSeat(agents, pickedBefore) && (
            hasSeat(prevAgents, pickedBefore) ||
            batch.some(function (ev) { return ev.change === 'deleted' && ev.seat === pickedBefore; })
        );

        window._cachedAgents = agents;
        clearModelCaches(batch);

        if (pickedRemoved) {
            var goneName = nameFor(pickedBefore, prevAgents, batch);
            window.activeAgentId = null;
            lastPickedSeat = '';
            if (document.getElementById('target-selector') &&
                typeof window.populateTargetSelector === 'function') {
                window.populateTargetSelector(agents);
            }
            showNotice(goneName + ' was removed; pick another model');
        } else {
            if (document.getElementById('target-selector') &&
                typeof window.populateTargetSelector === 'function') {
                window.populateTargetSelector(agents);
            }
            rememberPickedSeat();
            var addedEv = null;
            for (var i = batch.length - 1; i >= 0; i--) {
                if (batch[i] && batch[i].change === 'added') {
                    addedEv = batch[i];
                    break;
                }
            }
            if (addedEv) {
                var addedName = nameFor(addedEv.seat, agents, batch);
                showNotice(addedName + ' was added');
            }
        }

        if (typeof CustomEvent === 'function') {
            document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated', {
                detail: { agents: agents, events: batch }
            }));
        }
    }

    function scheduleReload(isRetry) {
        if (inFlight) {
            again = true;
            return;
        }
        if (retryTimer) {
            clearTimeout(retryTimer);
            retryTimer = null;
        }
        var batch = pendingEvents.slice();
        pendingEvents = [];
        var prevAgents = Array.isArray(window._cachedAgents) ? window._cachedAgents.slice() : [];
        var pickedBefore = currentPickedSeat() || lastPickedSeat;

        inFlight = fetch('/api/agents')
            .then(function (res) {
                if (!res || !res.ok) throw new Error('HTTP ' + (res ? res.status : 'network'));
                return res.json();
            })
            .then(function (data) {
                if (!data || !Array.isArray(data.agents)) {
                    throw new Error('unexpected /api/agents payload');
                }
                applyFreshAgents(data.agents, batch, prevAgents, pickedBefore);
            })
            .catch(function (err) {
                console.warn('[Relay] could not refresh model roster:', err);
                pendingEvents = batch.concat(pendingEvents);
                if (!isRetry) {
                    var wait = Number(api.retryMs);
                    if (!isFinite(wait) || wait < 0) wait = 5000;
                    retryTimer = setTimeout(function () {
                        retryTimer = null;
                        scheduleReload(true);
                    }, wait);
                }
            })
            .then(function () {
                inFlight = null;
                if (again) {
                    again = false;
                    scheduleReload(false);
                }
            });
    }

    function onRosterChanged(ev) {
        var d = ev && ev.detail;
        if (!d || typeof d !== 'object' || Array.isArray(d)) return;

        if (typeof d.seq === 'number' && isFinite(d.seq) && d.seq > 0) {
            if (lastSeq > 0 && d.seq <= lastSeq) return;
            lastSeq = d.seq;
        }

        hadEventSinceBlur = true;
        var change = typeof d.change === 'string' ? d.change : '';
        if (KNOWN_CHANGES[change]) {
            pendingEvents.push({
                seat: typeof d.seat === 'string' ? d.seat : '',
                change: change,
                name: typeof d.name === 'string' ? d.name : ''
            });
        }
        scheduleReload(false);
    }

    function bindDom() {
        var sel = document.getElementById('target-selector');
        if (sel && sel.dataset.rosterChangeBound !== '1') {
            sel.dataset.rosterChangeBound = '1';
            sel.addEventListener('change', function () {
                rememberPickedSeat();
                clearNotice();
            });
            rememberPickedSeat();
        }
    }

    document.addEventListener('hyperrelay:roster_changed', onRosterChanged);
    document.addEventListener('hyperrelay:stream-reconnected', function () {
        lastSeq = 0;
    });
    window.addEventListener('activeAgentChanged', rememberPickedSeat);
    window.addEventListener('blur', function () {
        hadEventSinceBlur = false;
    });
    window.addEventListener('focus', function () {
        if (!hadEventSinceBlur) {
            scheduleReload(false);
        }
        hadEventSinceBlur = false;
    });

    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', bindDom);
        } else {
            bindDom();
        }
    }
})();
