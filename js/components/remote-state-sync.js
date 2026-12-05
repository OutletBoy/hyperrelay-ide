// js/components/remote-state-sync.js
// SSE-driven mirror of the server's shared IDE state (chat, mode, relay, agent),
// so every open IDE window -- the desktop and a phone on Tailscale -- follows
// the same mode, relay and model.

// HOTFIX 2026-05-22 (upsilon): echo-suppression window for bridge state deltas.
// Every IDE-driven chat switch POSTs /api/ide/state which causes the server
// to broadcast back a bridge_state_delta confirming the chat we just set.
// Without this guard, if the IDE alternates rapidly (fork creation immediately
// after a poll, mid-stream switch, etc.) the bridge sync can receive a
// LATE-ARRIVING stale delta with the PRIOR chat and switch back to it,
// producing the chat flap the user reported during fork operations.
// Mechanism: track the last few chat names we ourselves asked the server to
// set; if a bridge delta's remoteChat matches any recent self-write within
// the suppression window, treat it as our own echo and do not re-switch.
const _selfWriteWindow = 3000; // milliseconds
const _selfWrites = []; // [{chat, t}]
function _recordSelfWrite(chatName) {
    if (typeof chatName !== 'string' || !chatName) return;
    const now = Date.now();
    _selfWrites.push({ chat: chatName, t: now });
    // Prune entries older than the window
    while (_selfWrites.length && now - _selfWrites[0].t > _selfWriteWindow) {
        _selfWrites.shift();
    }
}
function _isSelfWriteEcho(chatName) {
    if (typeof chatName !== 'string' || !chatName) return false;
    const now = Date.now();
    return _selfWrites.some(entry => entry.chat === chatName && now - entry.t <= _selfWriteWindow);
}
// Expose to global so ChatManager.switchChat + ChatManager.createChat can
// record their own writes before posting /api/ide/state.
window.__hrRecordSelfChatWrite = _recordSelfWrite;

// HOTFIX 2026-05-22 (relay-agent-echo): the same self-write/echo race
// applies to the active agent field on bridge_state_delta.  When the user
// clicks the relay toggle, toggleRelay POSTs /api/relay/state -> server's
// set_relay_state broadcasts a bridge_state_delta carrying the server's
// snapshot of {chat, mode, relay, agent}.  If the server's agent field
// has diverged from the IDE's target-selector value (which can happen
// after any prior chat-switch or rebuild-engine request that posted
// /api/ide/state with a different agent), _applyRemoteState below would
// call _applyAgentToIde(serverAgent) and SILENTLY SWAP the user's
// selected model out from under them.  Mirror the chat self-write
// pattern: callers pre-record the agent value they expect the server
// to echo; _applyRemoteState skips _applyAgentToIde when the incoming
// agent matches a recent self-write.
const _agentSelfWrites = []; // [{agent, t}]
function _recordAgentSelfWrite(agentId) {
    if (typeof agentId !== 'string' || !agentId) return;
    const now = Date.now();
    _agentSelfWrites.push({ agent: agentId, t: now });
    while (_agentSelfWrites.length && now - _agentSelfWrites[0].t > _selfWriteWindow) {
        _agentSelfWrites.shift();
    }
}
function _isAgentSelfWriteEcho(agentId) {
    if (typeof agentId !== 'string' || !agentId) return false;
    const now = Date.now();
    return _agentSelfWrites.some(entry => entry.agent === agentId && now - entry.t <= _selfWriteWindow);
}
// Expose to global so toggleRelay (and any future caller that posts a
// state-changing request without intending to swap the agent) can record
// the current target-selector value as the expected echo before posting.
window.__hrRecordSelfAgentWrite = _recordAgentSelfWrite;

class RemoteStateSync {
    constructor() {
        this._started = false;
        this._onSnapshot = (evt) => {
            this._handleSnapshotEvent(evt && evt.detail ? evt.detail : {}).catch(() => { });
        };
        this._onDelta = (evt) => {
            this._handleDeltaEvent(evt && evt.detail ? evt.detail : {}).catch(() => { });
        };
        this._onCommandAck = (evt) => {
            this._handleCommandAckEvent(evt && evt.detail ? evt.detail : {});
        };
    }

    start() {
        if (this._started) return;
        this._started = true;
        document.addEventListener('hyperrelay:bridge_state_snapshot', this._onSnapshot);
        document.addEventListener('hyperrelay:bridge_state_delta', this._onDelta);
        document.addEventListener('hyperrelay:bridge_command_ack', this._onCommandAck);
        console.log('[RemoteStateSync] Event-driven state sync started');
    }

    stop() {
        if (!this._started) return;
        document.removeEventListener('hyperrelay:bridge_state_snapshot', this._onSnapshot);
        document.removeEventListener('hyperrelay:bridge_state_delta', this._onDelta);
        document.removeEventListener('hyperrelay:bridge_command_ack', this._onCommandAck);
        this._started = false;
    }

    _getIdeChat() {
        return window.currentChat
            || (window.HyperRelay && window.HyperRelay.state && window.HyperRelay.state.currentChat)
            || 'default.json';
    }

    _getIdeRelay() {
        return typeof relayEnabled !== 'undefined' ? relayEnabled : false;
    }

    _getIdeAgent() {
        const sel = document.getElementById('target-selector');
        return sel ? sel.value : '';
    }

    async _handleSnapshotEvent(payload) {
        if (!payload || typeof payload !== 'object') return;
        if (!payload.running || !payload.state || typeof payload.state !== 'object') return;
        // Sprint 12.7 HOTFIX-roster-ready-gate: wait for roster fetch.
        if (window.__hyperRelayRosterReady) {
            await window.__hyperRelayRosterReady;
        }
        // Sprint 12.7 HOTFIX-snapshot-strips-agent (LA-reported flash
        // persisted past 38673a4 roster-ready gate): bridge_state_snapshot
        // carries state.agent sourced from session_state.json at bridge
        // boot, which can diverge from roster.json's active_agent_id
        // (the canonical source loadAgentsAndRoles already restored from
        // /api/agents).  When they disagree the snapshot's stale agent
        // overrides the just-restored selection, briefly showing the
        // wrong model.  Strip the agent field from the snapshot path
        // entirely -- bridge_state_delta still carries agent for actual
        // mutations (e.g. an agent change from another window), but initial
        // snapshot defers to the frontend's roster restoration.  Other
        // fields (chat / mode / relay) still applied normally.
        const stateNoAgent = Object.assign({}, payload.state);
        delete stateNoAgent.agent;
        await this._applyRemoteState(stateNoAgent);
    }

    async _handleDeltaEvent(payload) {
        if (!payload || typeof payload !== 'object') return;
        // Same roster-ready gate as snapshot path -- delta side has
        // the same race condition with bootstrap.
        if (window.__hyperRelayRosterReady) {
            await window.__hyperRelayRosterReady;
        }

        // Diagnostic 2026-05-22: log every bridge_state_delta arrival
        // unconditionally (incl. matching-agent cases) so we can see what
        // /api/agents/active's broadcast actually carried.
        console.log('[BridgeSync] DELTA event payload:', JSON.stringify({
            source: payload.source,
            state_agent: payload.state && payload.state.agent,
            delta_agent: payload.delta && payload.delta.agent,
            delta_relay: payload.delta && payload.delta.relay,
        }));

        if (payload.state && typeof payload.state === 'object') {
            await this._applyRemoteState(payload.state);
            return;
        }

        const delta = payload.delta;
        if (!delta || typeof delta !== 'object') return;

        await this._applyRemoteState({
            chat: typeof delta.chat === 'string' ? delta.chat : this._getIdeChat(),
            // fix-1: a delta naming no mode changes no mode (the shown mode may be a
            // chat's followed mode, which is never the saved pick).
            mode: typeof delta.mode === 'string' ? delta.mode : null,
            relay: typeof delta.relay === 'boolean' ? delta.relay : this._getIdeRelay(),
            agent: typeof delta.agent === 'string' ? delta.agent : this._getIdeAgent(),
        });
    }

    _handleCommandAckEvent(payload) {
        if (!payload || typeof payload !== 'object') return;
        if (payload.command === 'chat.revert' && payload.ok && typeof pollHistory === 'function') {
            pollHistory(true);
        }
    }

    async _applyRemoteState(remoteState) {
        if (!remoteState || typeof remoteState !== 'object') return;

        const validModes = ['strict_chat', 'chat', 'plan', 'code', 'heartbeat', 'semiauto', 'auto'];
        const remoteChat = (typeof remoteState.chat === 'string' && remoteState.chat) ? remoteState.chat : null;
        const remoteMode = (typeof remoteState.mode === 'string' && validModes.indexOf(remoteState.mode) !== -1)
            ? remoteState.mode
            : null;
        const remoteRelay = (typeof remoteState.relay === 'boolean') ? remoteState.relay : null;
        const remoteAgent = (typeof remoteState.agent === 'string' && remoteState.agent)
            ? remoteState.agent
            : null;

        const ideChat = this._getIdeChat();
        const ideRelay = this._getIdeRelay();
        const ideAgent = this._getIdeAgent();

        // HOTFIX 2026-05-22 (phi): chat auto-switch on bridge delta is
        // structurally racy. Every IDE-driven chat write produces a
        // bridge_state_delta echo, and any late-arriving stale delta from
        // before the user's switch can flip the active chat back. The
        // upsilon self-write window only catches echoes of the LATEST
        // write; deltas representing earlier-but-still-queued bridge state
        // were what reverted the fork in B-retest. The IDE owns its own
        // active chat -- a chat change made in another window does NOT need
        // to override what the user clicked into in this one (the inverse
        // sync via /api/ide/state still tells the server what this IDE picked).
        // The mode / agent / relay fields below are still mirrored because
        // those are global and intended to be bridged. Re-enable chat
        // auto-switch only if a future opt-in setting demands it.
        if (false && remoteChat && ideChat !== remoteChat) {
            if (_isSelfWriteEcho(remoteChat)) {
                // Echo of our own write
            } else {
                await loadChatList();
                await switchChat(remoteChat);
            }
        }

        // toolsfirst S5 fix-1: the mirrored field is the person's saved pick (a chat that
        // follows the AI's mode shows that instead), and it is applied fromRemote: it never
        // posts /set-mode and never moves this page's person-change counter -- another
        // window's pick never ends this chat's plan mode.
        let savedPick = null;
        try { savedPick = localStorage.getItem('hyperrelay_interaction_mode'); } catch (_) { /* private mode */ }
        if (remoteMode && savedPick !== remoteMode) {
            if (remoteMode === 'auto') localStorage.setItem('hyperrelay_auto_mode_ack', 'true');
            if (remoteMode === 'semiauto') localStorage.setItem('hyperrelay_semiauto_mode_ack', 'true');
            if (typeof setInteractionMode === 'function') {
                await setInteractionMode(remoteMode, {
                    skipHeartbeatLifecycle: true,
                    skipServerPersist: true,
                    suppressToast: true,
                    fromRemote: true,
                });
            }
        }

        if (remoteRelay !== null && ideRelay !== remoteRelay) {
            this._applyRelayToIde(remoteRelay);
        }

        if (remoteAgent && ideAgent !== remoteAgent) {
            // HOTFIX 2026-05-22 (relay-agent-echo): suppress agent-apply when
            // the incoming agent matches a recent self-write (the user clicked
            // the relay toggle and the server's stale agent field is echoing
            // back).  Only the user's actual agent selection via the
            // target-selector should change the IDE's active agent.
            if (_isAgentSelfWriteEcho(remoteAgent)) {
                // self-write echo -- ignore
            } else {
                this._applyAgentToIde(remoteAgent);
            }
        }

        if (remoteState.session) {
            window.activeAgenticSessionId = remoteState.session;
        }
    }

    _applyAgentToIde(agentId) {
        // Guard: Reject summarizer agents — they cannot be used for chat
        const isSummarizer = (_cachedAgents || []).some(a => a.id === agentId && a.is_summarizer);
        if (isSummarizer) {
            console.warn('[RemoteStateSync] BLOCKED: Cannot apply summarizer agent to chat:', agentId);
            return;
        }
        const sel = document.getElementById('target-selector');
        if (sel) {
            // Sprint 12.7 HOTFIX-ghost-agent (LA-reported 2026-05-22:
            // "When i select a model, delete the model and refresh the
            // page. it selects a model thats i never added, a ghost
            // model... we need to fix this or the list will be
            // populated with non exsistent models!").
            //
            // Prior behavior: if the incoming agentId did not exist as
            // a dropdown option, this method APPENDED a synthetic
            // <option value=agentId>agentId</option> and selected it.
            // That polluted the dropdown with stale/deleted agent IDs
            // and presented the user with a non-functional selection.
            //
            // New behavior: if the agent doesn't exist in the dropdown,
            // refuse to apply (don't add a ghost option, don't change
            // the selector).  Log a warning so the stale persistence
            // is visible.  User can manually pick a real agent; that
            // selection will overwrite the stale session_state.json
            // agent field via setActiveAgent.
            const exists = Array.from(sel.options).some(o => o.value === agentId);
            if (exists) {
                sel.value = agentId;
            } else {
                // Sprint 12.7 HOTFIX-no-model-sentinel: stale or deleted
                // agent ID arriving via bridge_state_snapshot.  Land on
                // the explicit "-- No Model Selected --" sentinel so
                // user sees an unambiguous empty state instead of the
                // selector silently keeping its prior value (or worse,
                // landing on the windsurf placeholder).
                console.warn('[RemoteStateSync] Stale/deleted agent ID', agentId,
                    '-- selector reset to no-model sentinel. Pick a real agent to repair persistence.');
                sel.value = '__none__';
                if (typeof activeAgentId !== 'undefined') {
                    activeAgentId = null;
                }
                return;
            }
        }
        if (typeof activeAgentId !== 'undefined') {
            activeAgentId = agentId;
        }
    }

    _applyRelayToIde(enabled) {
        if (typeof relayEnabled !== 'undefined') relayEnabled = enabled;
        localStorage.setItem('relayEnabled', String(enabled));
        const btn = document.getElementById('toggle-relay');
        if (btn) {
            btn.classList.remove('opacity-50', 'cursor-not-allowed');
            btn.title = 'Enable/Disable AI-to-AI relay summoning';
            btn.className = enabled
                ? 'bg-amber-600 text-white text-xs px-2 py-1 rounded transition-all flex items-center space-x-1'
                : 'bg-gray-600 text-gray-300 text-xs px-2 py-1 rounded transition-all flex items-center space-x-1';
        }
    }
}

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.RemoteStateSync = RemoteStateSync;

// ================================================================
// INSTANTIATION
// Must live here — ES6 modules are deferred; inline script ran before class was defined.
// ================================================================
window._remoteStateSync = new RemoteStateSync();
setTimeout(() => { window._remoteStateSync.start(); }, 2000);

// ================================================================
// EXPORTS
// ================================================================
export { RemoteStateSync };
