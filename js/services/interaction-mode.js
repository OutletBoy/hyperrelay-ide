// ================================================================
// T6.8a — Interaction Mode (Chat / Code / Auto)
// Extracted from index.html lines 509–643
// ================================================================

import { rebuildStreamClient } from './rebuild_stream_client.js';
import { state } from '../core/state.js';

// IIFE: sync #mode-select initial visuals + wire #mode-gear click on load
(function _initModeSelector() {
    // K5: paint #mode-select initial visuals + wire #mode-gear click.
    // (The native <select id='interaction-mode-selector'> retired at K5 Task 3.)
    //
    // B4-α defensive migration (2026-05-23): any persisted 'orchestra' mode
    // from before the Over Time UI removal gets remapped to 'code' so the
    // dropdown can paint cleanly on next page load. Covers BOTH persisted-mode
    // keys. Runs once per page load; becomes a no-op for everyone after the
    // first post-deploy load.
    if (localStorage.getItem('hyperrelay_interaction_mode') === 'orchestra') {
        localStorage.setItem('hyperrelay_interaction_mode', 'code');
        window.interactionMode = 'code';
    }
    if (localStorage.getItem('hyperrelay_last_non_heartbeat_interaction_mode') === 'orchestra') {
        localStorage.setItem('hyperrelay_last_non_heartbeat_interaction_mode', 'code');
    }
    // Mode audit (LA 2026-07-15): heartbeat removed from the roster (dead/KRONOS-parked).
    // Same migration shape as orchestra above: a persisted 'heartbeat' remaps to 'code'
    // so no one boots into an unselectable mode. KRONOS reverses this when it ships.
    if (localStorage.getItem('hyperrelay_interaction_mode') === 'heartbeat') {
        localStorage.setItem('hyperrelay_interaction_mode', 'code');
        window.interactionMode = 'code';
    }
    // C2 Slice F1 (2026-06-29): the Sprint-12.7 S1 `chat -> strict_chat` persisted-mode
    // remap is REMOVED. `chat` is now a live, distinct conversational mode (web + local
    // read); remapping it would silently clobber a user-selected CHAT on reload.
    // (The B4-alpha `orchestra -> code` migration above stays -- orchestra is genuinely retired.)
    var rememberedNonHeartbeat = localStorage.getItem('hyperrelay_last_non_heartbeat_interaction_mode');
    if (window.interactionMode && window.interactionMode !== 'heartbeat') {
        window.lastNonHeartbeatInteractionMode = window.interactionMode;
        localStorage.setItem('hyperrelay_last_non_heartbeat_interaction_mode', window.interactionMode);
    } else {
        window.lastNonHeartbeatInteractionMode = rememberedNonHeartbeat || 'code';
    }
    _applyModeVisuals(window.interactionMode);
    var gear = document.getElementById('mode-gear');
    if (gear) gear.addEventListener('click', _handleGearClick);
})();

function _isValidInteractionMode(mode) {
    // C2 Slice F1: web_chat + chat are live conversational modes (AXIS-1 in mode_policy.py).
    // F3: bypass (true yolo) is a live, user-selectable mode (AXIS-1/AXIS-2 live since Slices B/C).
    // `orchestra` DE-LISTED (LA 2026-07-20, ADR-059 rename pass): ruled dead (a defunct early
    // loops experiment, not returning). A persisted 'orchestra' is remapped to 'code' by the
    // IIFE migration above BEFORE this gate, so no one boots into an unselectable mode; the
    // wider orchestra subsystem removal is a banked cleanup slice, not this change.
    // heartbeat removed (LA 2026-07-15 mode audit): dead/KRONOS-parked -- not selectable
    // until KRONOS revives it (backend mode_policy row + controller infra retained).
    return ['strict_chat', 'web_chat', 'chat', 'plan', 'code', 'semiauto', 'auto', 'bypass'].indexOf(mode) !== -1;
}

// ADR-065 T3: the Talk modes expose NO exec/edit tiers, so a live mid-stream downgrade INTO one
// makes the backend AXIS-1 gate refuse every subsequent tool call for the rest of the reply. This
// set drives the one honest "tools are stopped" notice below (kept in lockstep with mode_policy.py
// _AVAILABILITY: strict_chat / web_chat / chat expose only reads + net-read, never a consequential tier).
var _TALK_MODES = ['strict_chat', 'web_chat', 'chat'];

function _isTalkMode(mode) {
    return _TALK_MODES.indexOf(mode) !== -1;
}

// toolsfirst S5 fix-1: a mode the AI set is followed for ONE chat ({chat: mode}) and is
// never written to the person's saved pick, so a reload or another chat never inherits
// it. The person-change counter ({page, seq}) rides every send; the server reads a MOVE
// of the counter as the person's own change -- never the mode word, which a device that
// missed the AI's event still sends unchanged. seq moves only on this page's own pick.
var _followedByChat = {};
var _readGen = {};               // chat -> generation; a read older than an event is dropped
var _personChangeSeq = 0;
var _pageId = (function () {
    try {
        var a = new Uint8Array(8);
        window.crypto.getRandomValues(a);
        return 'pg-' + Array.prototype.map.call(a, function (n) { return (n + 256).toString(16).slice(1); }).join('');
    } catch (_) { return 'pg-' + Date.now().toString(16) + Math.random().toString(16).slice(2, 10); }
})();

function _openChat() {
    return window.currentChat || 'default.json';
}

// The person's saved pick (every chat without a followed mode shows it).
function _savedPick() {
    var saved = null;
    try { saved = localStorage.getItem('hyperrelay_interaction_mode'); } catch (_) { /* private mode */ }
    return (saved && (_isValidInteractionMode(saved) || saved === 'heartbeat')) ? saved : 'code';
}

function modeChangeMark() {
    return { page: _pageId, seq: _personChangeSeq };
}

// Paint the open chat's mode: its followed mode, else the person's pick. Nothing is posted.
function _showOpenChatMode(reason) {
    var shown = _followedByChat[_openChat()] || _savedPick();
    if (shown === window.interactionMode) return;
    window.interactionMode = shown;
    _applyModeVisuals(shown);
    if (typeof window.isAutoPilotMode !== 'undefined') window.isAutoPilotMode = (shown === 'auto' || shown === 'semiauto');
    document.dispatchEvent(new CustomEvent('hyperrelay:interaction-mode-committed', {
        detail: { mode: shown, options: { fromServer: true, reason: reason } }
    }));
}

// Record the AI's mode for *chat*. A mode equal to the person's pick needs no follow.
function _follow(chat, page) {
    if (page === _savedPick()) delete _followedByChat[chat];
    else _followedByChat[chat] = page;
}

function _followable(mode) {
    var page = mode === 'semi_auto' ? 'semiauto' : mode;
    return (typeof page === 'string' && _isValidInteractionMode(page) && page !== 'bypass') ? page : '';
}

// On opening a chat, ask the server what this chat's mode is and who set it, so a
// device that missed the AI's event (asleep, or opened the chat later) shows the truth.
// Only by == 'ai' is followed; the person's own (or a page's) mode ends any follow. A
// failed read keeps what is shown; the next open reads again. Posts nothing.
// One chat switch announces itself from both chat writers (state.js, chat-list.js); a
// read already on its way for that chat answers both.
var _readsInFlight = {};
function _readChatMode(chat) {
    if (_readsInFlight[chat]) return _readsInFlight[chat];
    var gen = (_readGen[chat] || 0) + 1;
    _readGen[chat] = gen;
    var url = '/api/engine-rebuild/session-mode?chat=' + encodeURIComponent(chat);
    if (window.activeAgentId) url += '&agent_id=' + encodeURIComponent(window.activeAgentId);
    var p = fetch(url).then(function (r) { return r.json(); }).then(function (body) {
        if (_readGen[chat] !== gen || !body || body.ok !== true) return false;
        if (body.by === 'ai') {
            var page = _followable(body.mode);
            if (!page) {
                console.warn('[InteractionMode] session-mode answer ignored: not a mode the selector follows:', body.mode);
                return false;
            }
            _follow(chat, page);
        } else if (body.by === 'person') {
            delete _followedByChat[chat];
        }
        if (chat === _openChat()) _showOpenChatMode('chat-open');
        return true;
    }).catch(function () { return false; }).then(function (ok) {
        delete _readsInFlight[chat];
        return ok;
    });
    _readsInFlight[chat] = p;
    return p;
}

document.addEventListener('hyperrelay:chat-changed', function (e) {
    var chat = (e && e.detail && e.detail.chat) || _openChat();
    _showOpenChatMode('chat-switch');
    _readChatMode(chat);
});
// A chat already open when this module loads (a reload) is read once too.
if (window.currentChat) _readChatMode(window.currentChat);

function _getInteractionModeLabel(mode) {
    // Rename pass (ADR-059): the mode-committed toast is built from the SINGLE
    // source (mode-catalogue) -- glyph + benefit-named display_name + the plain-
    // benefit subtitle -- so the toast never drifts from the picker's names. The
    // former hardcoded label map (which duplicated the roster + carried the retired
    // orchestra entry) is gone. Unknown mode -> '' (caller skips the toast).
    var entry = (window.ModeCatalogue && window.ModeCatalogue.getMode)
        ? window.ModeCatalogue.getMode(mode) : null;
    if (!entry) return '';
    return entry.glyph + ' ' + entry.display_name +
        (entry.subtitle ? ' — ' + entry.subtitle : '');
}

// C2 G-R2: recover a provably-live session id from the pending approval card when
// window.activeAgenticSessionId is absent (the Rebuild transport never sets it -- it
// emits no session_start event). The approval card pins its server-issued session id on
// `.rac-card[data-session-id]` (rebuild-approval-card.js) and is present in the DOM
// exactly while an approval is outstanding, so it IS a live session by construction.
// The most recent card wins; a resolved card that lingers in an error/expired state
// still carries the correct current-session id. Best-effort: any lookup failure falls
// through to '' and the push is simply skipped (the next turn re-seeds the broker).
function _pendingApprovalSessionId() {
    try {
        var cards = document.querySelectorAll('.rac-card[data-session-id]');
        for (var i = cards.length - 1; i >= 0; i--) {
            var sid = cards[i].getAttribute('data-session-id');
            if (sid) return sid;
        }
    } catch (_) { /* non-DOM env / query unsupported -- non-fatal, stay best-effort */ }
    return '';
}

async function commitInteractionMode(mode, options) {
    if (!_isValidInteractionMode(mode)) return false;
    options = options || {};

    // C2 Slice D: a live mid-stream mode change reaches the server broker.
    // commitInteractionMode is the single funnel every committed mode passes through, so
    // the broker stays in sync with the just-persisted mode.
    // C2 F3: forward options.consent so a live switch to BYPASS carries the typed confirm
    // word the /set-mode route requires (the modal supplies it; other modes omit it).
    //
    // C2 G-R2 (mid-pause push fix): the Rebuild transport emits NO session_start event,
    // so sessionStartHandler -- the sole setter of window.activeAgenticSessionId on the
    // chat path -- never fires, and a bare `if (window.activeAgenticSessionId)` guard
    // silently dropped EVERY mid-pause mode change. Resolve a live session id from
    // whichever source exists: the global first (Stable path / external streams still
    // set it), else the pending approval card's own server session id -- provably live
    // by construction while an approval is outstanding.
    //
    // C2-RCA (2026-07-20, mid-stream mode-switch fix): neither source above exists for a
    // switch sent BEFORE the first tool call pauses (no session_start, no approval card
    // yet) -- proven live: a bypass switch completed well before any tool ran left the
    // audit log reading mode "auto" across the whole turn (relay/audit/
    // 10722414ba9a4273a0a572c79fbc26f0.jsonl). `chat` + `agentId` are known from the
    // moment the turn was sent, independent of any SSE event; the /set-mode route's
    // _resolve_session_id (server/routes/stream_request_parser.py) resolves them to the
    // EXACT SAME dispatcher key the turn's chat POST already resolved, so this closes the
    // gap with the identical function both paths share rather than a new keyspace.
    var _liveSessionId = window.activeAgenticSessionId || _pendingApprovalSessionId();
    var _liveChat = window.currentChat || '';
    var _liveAgentId = window.activeAgentId || '';
    // toolsfirst S5: the open chat's selector shows a mode the AI set (followServerMode).
    // The person's own pick tells the server at once, so it is never mistaken for the
    // page's old mode on the next send. fix-1: a mode applied from ANOTHER window's state
    // (options.fromRemote, remote-state-sync.js) is never pushed: only the person on
    // this page ends this chat's plan mode, never a second device's echo. A chat switch's
    // re-apply of the saved pick (options.pageSync, heartbeat-mode-controller.js) is not
    // the person's pick either.
    var _fromRemote = !!(options.fromRemote || options.pageSync);
    var _followed = !!_followedByChat[_openChat()];

    // A live push only matters while an actual turn is streaming -- state.isStreaming
    // spans the whole turn including any approval pause (approvalHandler never clears
    // it), so it covers both the mid-pause and the mid-stream-pre-first-tool gap. An
    // idle mode switch (no turn running) has no server-side mode to diverge from, so it
    // commits below without a round trip.
    if (!_fromRemote && (state.isStreaming || _followed) && (_liveSessionId || _liveChat)) {
        var _ack = await rebuildStreamClient.setMode(
            { sessionId: _liveSessionId, chat: _liveChat, agentId: _liveAgentId },
            mode,
            options.consent
        );
        // The UI mode chip must never show a mode the server did not ACK: a failed or
        // dropped push repaints the mode still actually in effect and surfaces the
        // failure visibly -- never a silent local flip (the exact defect the LA's repro
        // proved: the picker showed 'bypass' while the server kept running 'auto').
        if (!_ack || !_ack.ok) {
            _applyModeVisuals(window.interactionMode);   // the open chat's shown mode
            if (typeof showToast === 'function') {
                showToast('Mode change to ' + mode + ' was not applied by the server -- staying on the current mode.', 'error');
            }
            return false;
        }

        // ADR-065 T3: the switch LANDED live mid-reply. If it is a DOWNGRADE into a Talk mode, the
        // backend AXIS-1 gate now refuses every subsequent tool call this turn -- surface ONE honest
        // notice so the user knows their emergency brake took effect (the per-call refusal already
        // rides the transcript as an error tool_result; this is the single un-spammy summary). Fires
        // only on a genuine mid-stream switch (inside the isStreaming/ack-ok branch) and only into a
        // Talk mode, so it is at most one toast per switch, never per-refusal.
        if (state.isStreaming && _isTalkMode(mode) && typeof showToast === 'function') {
            showToast('Switched to ' + mode + ' -- tool actions are stopped for the rest of this reply.', 'warning');
        }
    }

    // The person's pick is saved for every chat, as before. A pick made on THIS page ends
    // the open chat's followed mode and moves the person-change counter the sends carry;
    // another window's pick does neither (the open chat keeps showing what the AI set).
    if (!_fromRemote) {
        delete _followedByChat[_openChat()];
        _personChangeSeq += 1;
    }
    var _shown = _followedByChat[_openChat()] || mode;
    window.interactionMode = _shown;
    localStorage.setItem('hyperrelay_interaction_mode', mode);
    if (mode !== 'heartbeat') {
        window.lastNonHeartbeatInteractionMode = mode;
        localStorage.setItem('hyperrelay_last_non_heartbeat_interaction_mode', mode);
    }

    if (!options.skipServerPersist) {
        var ideStatePayload = options.ideStatePayload && typeof options.ideStatePayload === 'object'
            ? options.ideStatePayload
            : { mode: mode };
        fetch('/api/ide/state', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(ideStatePayload)
        }).catch(function () { });
    }

    _applyModeVisuals(_shown);
    if (typeof window.isAutoPilotMode !== 'undefined') window.isAutoPilotMode = (_shown === 'auto' || _shown === 'semiauto');

    if (!options.suppressToast) {
        var label = _getInteractionModeLabel(mode);
        if (label && typeof showToast === 'function') showToast(label, 'info');
    }

    document.dispatchEvent(new CustomEvent('hyperrelay:interaction-mode-committed', {
        detail: { mode: _shown, options: options }
    }));
    return true;
}

async function setInteractionMode(mode, options) {
    if (!_isValidInteractionMode(mode)) return false;
    options = options || {};

    var autoAckKey = (window.HRAutoModeCopy && window.HRAutoModeCopy.STORAGE_KEY) || '';
    if (!options.skipConfirmations && mode === 'auto' && (!autoAckKey || !localStorage.getItem(autoAckKey))) {
        if (!window.HRAutoModeCopy || typeof window.HRAutoModeCopy.openAutoDialog !== 'function') {
            _applyModeVisuals(window.interactionMode);
            return false;
        }
        var autoConfirmed = await window.HRAutoModeCopy.openAutoDialog();
        if (!autoConfirmed) {
            _applyModeVisuals(window.interactionMode);
            return false;
        }
        if (autoAckKey) localStorage.setItem(autoAckKey, 'true');
    }

    if (!options.skipConfirmations && mode === 'semiauto' && !localStorage.getItem('hyperrelay_semiauto_mode_ack')) {
        var semiautoConfirmed = confirm(
            '🔁 Semi-Auto Mode — Code Edits Auto-Accepted\n\n' +
            '• All file edits will be accepted automatically.\n' +
            '• Terminal commands and customizations still require manual approval.\n\n' +
            'Enable Semi-Auto Mode?'
        );
        if (!semiautoConfirmed) {
            _applyModeVisuals(window.interactionMode);
            return false;
        }
        localStorage.setItem('hyperrelay_semiauto_mode_ack', 'true');
    }

    // C2 F3: BYPASS (true yolo) entry is a per-entry (stateless) typed-consent modal.
    // Selecting bypass NEVER commits directly -- the modal is the SOLE UI entry (Ctrl+M
    // excludes it). On the typed-word match the modal's onConfirm drives the single funnel
    // commitInteractionMode('bypass') and forwards the consent word to the live set-mode
    // route; cancel/dismiss/backdrop leaves the mode unchanged and repaints the prior mode.
    // NO persisted consent flag -- the modal shows on EVERY entry (stateless per-entry).
    // UNCONDITIONAL (CQ/Spec 2026-07-15): the bypass gate does NOT honor
    // skipConfirmations. Unlike auto/semiauto (where the flag replays a one-time ack for
    // programmatic restore), bypass is the highest-danger mode and the modal is its SOLE
    // entry -- a skipConfirmations caller must NEVER be able to enter modal-less bypass.
    // (Restore-on-load reads window.interactionMode directly in bootstrap.js and never
    // routes through here, so this cannot pop a modal on reload.)
    if (mode === 'bypass') {
        if (window.BypassConsentModal && typeof window.BypassConsentModal.open === 'function') {
            window.BypassConsentModal.open({
                onConfirm: function () {
                    // Forward the consent word; the live /set-mode route requires it for bypass.
                    commitInteractionMode('bypass', Object.assign({}, options, { consent: 'bypass' }));
                },
                onCancel: function () { _applyModeVisuals(window.interactionMode); }
            });
        } else {
            // Fail-closed: with no modal available, do NOT silently enter true yolo.
            _applyModeVisuals(window.interactionMode);
        }
        return false;
    }

    // B4-α (2026-05-23): the T3.4 unconditional setTimeout(toggleOrchestraPanel, 150)
    // block was removed with the Over Time UI. Orchestra is no longer reachable via
    // dropdown / Ctrl+M; the OrchestraModeController dead-code branch below remains
    // intact for reversibility. If a future slice restores the dropdown entry without
    // also restoring panel-auto-open behavior, document the omission explicitly.

    // Orchestra mode: intercept enter/exit before heartbeat pass-through
    if (window.OrchestraModeController && typeof window.OrchestraModeController.handleModeChange === 'function') {
        var orchestraResult = await window.OrchestraModeController.handleModeChange(mode, options);
        if (orchestraResult !== null && orchestraResult !== undefined) {
            return orchestraResult;
        }
    }

    if (window.HeartbeatModeController && typeof window.HeartbeatModeController.handleModeChange === 'function') {
        return window.HeartbeatModeController.handleModeChange(mode, options);
    }
    return commitInteractionMode(mode, options);
}

function _applyModeVisuals(mode) {
    var btn = document.getElementById('mode-select');
    if (!btn) return;
    btn.classList.remove(
        'border-gray-500', 'border-teal-400', 'border-emerald-400', 'border-violet-400', 'border-cyan-500',
        'border-rose-400', 'border-rose-500', 'border-blue-400', 'border-amber-500',
        'ring-1', 'ring-rose-400/40', 'ring-rose-500/60', 'ring-amber-500/50', 'ring-blue-400/50'
    );
    if (mode === 'strict_chat') {
        btn.classList.add('border-gray-500');
    } else if (mode === 'web_chat') {
        btn.classList.add('border-teal-400');
    } else if (mode === 'chat') {
        btn.classList.add('border-emerald-400');
    } else if (mode === 'plan') {
        btn.classList.add('border-violet-400');
    } else if (mode === 'code') {
        btn.classList.add('border-cyan-500');
    } else if (mode === 'semiauto') {
        btn.classList.add('border-blue-400', 'ring-1', 'ring-blue-400/50');
    } else if (mode === 'auto') {
        btn.classList.add('border-amber-500', 'ring-1', 'ring-amber-500/50');
    } else if (mode === 'bypass') {
        // F3: BYPASS (true yolo) escalates WITHIN the project's one destructive
        // family (rose; frontend-design sec.4) -- a DEEPER rose-500 + a stronger /60
        // ring than the family's lighter uses, not a second hue. The
        // persistent danger badge is the primary disclosure; this is the at-rest signal.
        btn.classList.add('border-rose-500', 'ring-1', 'ring-rose-500/60');
    }
    // S1 (Sprint 12.7): glyph + label come from the shared mode-catalogue
    // (single source). The local glyphMap/labelMap duplication is removed --
    // mode-catalogue.js is now the one place the roster's display vocabulary lives.
    var entry = (window.ModeCatalogue && window.ModeCatalogue.getMode)
        ? window.ModeCatalogue.getMode(mode) : null;
    var glyphEl = document.getElementById('mode-glyph');
    var labelEl = document.getElementById('mode-current');
    if (glyphEl) glyphEl.textContent = entry ? entry.glyph : '';
    // Rename pass (ADR-059): the at-rest chip shows the benefit-named display_name
    // (compact -- the subtitle lives in the picker, not the chip). Falls back to the
    // raw id for a mode the catalogue lacks metadata for (fail-open display).
    if (labelEl) labelEl.textContent = entry ? entry.display_name : mode;
    _applyGearVisibility(mode);
}

// Gear-visibility per the gear-routing table. HIDDEN for the no-config modes
// (strict_chat / web_chat / chat / plan / code / bypass); VISIBLE for semiauto / auto / heartbeat.
// C2 Slice F1: web_chat + chat join the no-gear conversational set. F2: plan joins it too.
// F3: bypass joins it -- true yolo has NO autopilot panel; the danger badge is its only affordance.
function _applyGearVisibility(mode) {
    var gear = document.getElementById('mode-gear');
    if (!gear) return;
    if (mode === 'strict_chat' || mode === 'web_chat' || mode === 'chat' || mode === 'plan' || mode === 'code' || mode === 'bypass') {
        gear.hidden = true;
    } else {
        gear.hidden = false;
    }
}

// K5: gear click handler per spec §4 gear-routing table.
// SILENT-FAIL on missing target per spec §4 missing-target paragraph.
function _handleGearClick() {
    var mode = window.interactionMode;
    if (mode === 'auto' || mode === 'semiauto') {
        if (typeof window.toggleAutopilotPanel === 'function') {
            window.toggleAutopilotPanel();
        }
    } else if (mode === 'heartbeat') {
        if (window.settingsModal && typeof window.settingsModal.open === 'function') {
            window.settingsModal.open({ tab: 'customizations' });
        }
    }
    // strict_chat/chat/code: gear is hidden so this branch is unreachable; no-op fallthrough.
    // orchestra: removed at B4-α (2026-05-23) when the Over Time UI was retired.
}

// toolsfirst S5: the AI entered or left plan mode in this chat (a chatsync
// `mode_changed` event, chat-sync.js). The selector shows the truth on this device
// WITHOUT posting the mode anywhere -- the server set it. An event for another chat,
// or one carrying a mode the selector does not offer (or bypass, which only the
// person's typed consent turns on), is ignored with one console line.
// fix-1: the followed mode belongs to that chat only, and is never saved as the pick.
function followServerMode(mode, chatId) {
    var page = _followable(mode);
    var here = _openChat();
    if (chatId && chatId !== here) return false;
    if (!page) {
        console.warn('[InteractionMode] mode_changed ignored: not a mode the selector follows:', mode);
        return false;
    }
    _readGen[here] = (_readGen[here] || 0) + 1;      // an older open-read never overrides this
    _follow(here, page);
    _showOpenChatMode('mode-changed');
    return true;
}

function _isTerminalCommandDangerous(tool, params) {
    if (tool !== 'run_terminal') return false;
    var cmd = ((params && (params.command || params.cmd)) || '').toLowerCase().trim();
    if (!cmd) return false;
    var patterns = [
        /\brm\s+(-rf|-r\s+-f|-fr)\b/,
        /\brm\s+-r\b.*\//,
        /\bdel\s+\/s\b/,
        /\bformat\s+[a-z]:/,
        /\bmkfs\b/,
        /\bsudo\b/,
        /\bchmod\s+777\b/,
        /\|\s*(ba)?sh\b/,
        /\|\s*python\b/,
        /\bdd\s+if=/,
        /\b(shutdown|reboot|halt|poweroff)\b/,
        /\breg\s+(delete|add)\b/,
        /\bnet\s+(user|stop)\b/,
        /\bdiskpart\b/,
        /\b(curl|wget)\b.*\|\s*(ba)?sh/
    ];
    for (var i = 0; i < patterns.length; i++) {
        if (patterns[i].test(cmd)) return true;
    }
    return false;
}

// ── Window Exposures ──
window.commitInteractionMode = commitInteractionMode;
window.setInteractionMode = setInteractionMode;
window._applyModeVisuals = _applyModeVisuals;
window._applyGearVisibility = _applyGearVisibility;
window._handleGearClick = _handleGearClick;
window._isTerminalCommandDangerous = _isTerminalCommandDangerous;
window.followServerMode = followServerMode;
window.modeChangeMark = modeChangeMark;

// ── Exports ──
export { commitInteractionMode, setInteractionMode, _applyModeVisuals, _applyGearVisibility, _handleGearClick, _isTerminalCommandDangerous, followServerMode, modeChangeMark };
