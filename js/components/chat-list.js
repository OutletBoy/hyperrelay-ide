// js/components/chat-list.js
// T6.4c: loadChatList, switchChat, createNewChat, renameCurrentChat,
//        deleteCurrentChat extracted from index.html

// HOTFIX 2026-05-22: Sprint 12.7 S7 polish localStorage restore must fire only
// on the bootstrap loadChatList call -- subsequent calls from createNewChat /
// renameCurrentChat / deleteCurrentChat were reverting currentChat to the
// stale hr.lastChat value, producing the new-chat -> previous-chat flap.
let s7RestoreCompleted = false;

async function syncChatHostAndHeartbeatMode() {
    if (window.ChatSwitcher && typeof window.ChatSwitcher.sync === 'function') {
        window.ChatSwitcher.sync();
    }
    if (window.PhoneChatStrip && typeof window.PhoneChatStrip.sync === 'function') {
        window.PhoneChatStrip.sync();
    }
    if (typeof window.syncHeartbeatModeForCurrentChat === 'function') {
        try {
            await window.syncHeartbeatModeForCurrentChat({ suppressToast: true });
        } catch (error) {
            console.warn('[Chat List] Failed to sync Heartbeat mode for current chat:', error);
        }
    }
}

// B5-iii-a M5 (Helper-caught twice, 2026-07-12): EVERY currentChat mutation
// must reflect the per-(chat,agent) model dropdown, or the control shows the
// PRIOR chat's override after any chat change (switch, create, rename,
// delete-fallback...). Patching seams one-by-one shipped the bug twice --
// createNewChat was missed after switchChat was fixed -- so this SETTER is the
// single choke point: assign through it, never directly.
function _setCurrentChat(filename) {
    currentChat = filename;
    window.currentChat = currentChat;
    if (typeof window._reflectChatModelForActiveAgent === 'function') {
        try { window._reflectChatModelForActiveAgent(); } catch (e) { /* swallow */ }
    }
    // Window-race slice 4a: announce the change instead of growing a second list
    // of direct hooks beside the one above. The active-grants chip subscribes --
    // it resolves the live session id through a CHAT-STAMPED entry, so a chat it
    // cannot yet name is an identity it cannot yet prove. On a reload the chip
    // mounts and asks before this setter has ever run, gets '' and hides itself
    // while a session grant is live server-side; on a chat switch it would keep
    // showing the previous chat's count. One announcement fixes both, and any
    // future chat-scoped surface can listen rather than be wired in here.
    try {
        document.dispatchEvent(new CustomEvent('hyperrelay:chat-changed', {
            detail: { chat: currentChat },
        }));
    } catch (e) { /* swallow -- a chat switch must never fail on a notification */ }
}

async function loadChatList() {
    try {
        const response = await fetch('/api/chats');
        if (!response.ok) return;
        const data = await response.json();
        availableChats = data.files || [];
        window.availableChats = availableChats;

        const selector = document.getElementById('chat-selector');
        selector.innerHTML = '';

        availableChats.forEach(chat => {
            const option = document.createElement('option');
            option.value = chat;
            option.textContent = chat.replace('.json', '');
            if (chat === currentChat) option.selected = true;
            selector.appendChild(option);
        });

        // T1.0 §6B: Ensure currentChat is valid; fall back to default.json
        if (availableChats.length > 0 && !availableChats.includes(currentChat)) {
            _setCurrentChat(availableChats.includes('default.json') ? 'default.json' : availableChats[0]);
        }

        // Sprint 12.7 S7 polish (LA-directed 2026-05-18): restore last-active
        // chat from localStorage if it's still in the available list and
        // differs from the resolved currentChat. Deferred to next tick via
        // setTimeout(0) so the dropdown + selector renders complete before
        // switchChat fires its own re-render lifecycle, while minimizing the
        // visible window of the default-chat state. Silent failure if the chat
        // was deleted between sessions; the resolved currentChat stays.
        // HOTFIX 2026-05-22: gated to first call only via s7RestoreCompleted.
        // Subsequent loadChatList calls (from createNewChat / rename / delete)
        // must not re-trigger restore -- those callers have already set
        // currentChat intentionally and the stale hr.lastChat would revert it.
        if (!s7RestoreCompleted) {
            s7RestoreCompleted = true;
            try {
                var savedChat = localStorage.getItem('hr.lastChat');
                if (savedChat && savedChat !== currentChat && availableChats.includes(savedChat)) {
                    setTimeout(function () {
                        if (typeof window.switchChat === 'function') {
                            window.switchChat(savedChat);
                        }
                    }, 0);
                } else if (savedChat && !availableChats.includes(savedChat)) {
                    // Stale entry: chat was deleted between sessions.
                    try { localStorage.removeItem('hr.lastChat'); } catch (e) {}
                }
            } catch (e) {}
        }

        _setCurrentChat(currentChat);
        if (selector) selector.value = currentChat;
        await syncChatHostAndHeartbeatMode();

        // Sprint 12.6 Slice 9 -- initial-load provenance pill refresh.
        // If the active chat at boot is a fork, the pill must mount once
        // the dropdown's chat list is populated (the pill needs the list
        // to detect whether the parent chat still exists for the
        // clickable-vs-degraded discriminator). Fire-and-forget; pill
        // failure must not stall the bootstrap path.
        if (typeof window !== 'undefined' && window.ProvenancePill &&
            typeof window.ProvenancePill.refresh === 'function') {
            window.ProvenancePill.refresh(currentChat, {
                availableChats: Array.isArray(window.availableChats) ? window.availableChats : [],
                onNavigate: function (parentId) {
                    if (typeof window.switchChat === 'function') window.switchChat(parentId);
                },
            }).catch(function () { /* swallow */ });
        }
    } catch (error) {
        console.error('Failed to load chat list:', error);
    }
}

// Sprint 12.6 Slice 9 -- post-fork auto-switch hook.
//
// Refresh the chat list dropdown so the freshly-created fork appears as
// a flat sibling entry (spec section 7.3), switch the active chat to the
// fork, seed the prompt input with the anchor text (spec section 11),
// and trigger the provenance-pill render against the new chat (spec
// section 5.2). This is the single ordered entry point revert_service
// hands off to after the backend /fork round-trip returns; surfaces
// upstream (the chat selector, the chat-history poller, the prompt
// input, the pill host) all converge on the new state by the time the
// returned Promise resolves.
async function openForkChat(forkChatId, anchorText) {
    if (typeof forkChatId !== 'string' || !forkChatId) return;
    // 1. Pull the dropdown's chat list so the new fork is observable
    //    before the switch attempts to highlight it.
    try { await loadChatList(); } catch (_) { /* swallow -- best-effort */ }

    // 2. Switch the active chat. switchChat owns the full lifecycle:
    //    abort streams, swap currentChat + window.currentChat, clear the
    //    chat-history DOM, poll fresh history, refresh the context wheel.
    try { await switchChat(forkChatId); } catch (_) { /* swallow */ }

    // 3. Seed the prompt input with the anchor text and focus per spec
    //    section 11.4 (cursor at end). Silent overwrite per section 11.2.
    if (typeof document !== 'undefined') {
        const input = document.getElementById('prompt-input');
        if (input) {
            const seed = typeof anchorText === 'string' ? anchorText : '';
            input.value = seed;
            input.focus();
            if (typeof input.setSelectionRange === 'function') {
                try { input.setSelectionRange(seed.length, seed.length); } catch (_) { /* swallow */ }
            }
        }
    }

    // 4. Refresh the provenance pill against the new chat. The pill
    //    component reads the chat file's fork_provenance sentinel and
    //    mounts the clickable or degraded variant accordingly. A chat
    //    that is not a fork resolves to an empty pill host.
    if (typeof window !== 'undefined' && window.ProvenancePill &&
        typeof window.ProvenancePill.refresh === 'function') {
        try {
            await window.ProvenancePill.refresh(forkChatId, {
                availableChats: Array.isArray(window.availableChats) ? window.availableChats : [],
                onNavigate: function (parentId) {
                    if (typeof window.switchChat === 'function') {
                        window.switchChat(parentId);
                    }
                },
            });
        } catch (_) { /* swallow -- pill failure must not stall the switch */ }
    }
}

// Switch to a different chat
async function switchChat(filename) {
    // Sprint 12.7 S7 polish (LA-directed 2026-05-18): persist the active chat
    // for reload restoration via loadChatList's restore hook below. Server-side
    // /api/ide/state sync is preserved further down; localStorage is the
    // client-side fallback so the IDE remembers the selection even if the
    // server-side session expires.
    try { localStorage.setItem('hr.lastChat', filename); } catch (e) {}

    if (isShellMode && window.HyperRelayApp && typeof window.HyperRelayApp.switchChat === 'function') {
        _setCurrentChat(filename);
        // Sprint 12.7 Pre-K4 Item 3 LA revision 2026-05-22 -- per-chat artifact panel state.
        // Apply this chat's persisted open/closed state. Replaces the prior close-on-switch
        // hook so switching to a chat that had the panel open re-opens it. typeof-guarded so
        // the chat switch never blocks on artifact-module load failure.
        if (typeof window.applyArtifactPanelForCurrentChat === 'function') {
            try { window.applyArtifactPanelForCurrentChat(); } catch (e) { /* swallow */ }
        }
        // BUG 26 FIX: Sync chat selector dropdown after shell-mode switch
        var _sel = document.getElementById('chat-selector');
        if (_sel) _sel.value = filename;
        await window.HyperRelayApp.switchChat(filename);
        if (typeof refreshContextWheel === 'function') refreshContextWheel(true);
        await syncChatHostAndHeartbeatMode();
        return;
    }
    if (filename === currentChat) return;

    // PHASE 35.7: Use unified abort function
    abortAllStreams({ silent: true, source: 'SWITCH-CHAT' });

    _setCurrentChat(filename);
    // Sprint 12.7 Pre-K4 Item 3 LA revision 2026-05-22 -- per-chat artifact panel state.
    // Apply the new chat's persisted open/closed state (open if was open, closed if was
    // closed). LA verbatim: "switching to chats that had the window open it must remain
    // at that state." typeof-guarded for artifact-module load resilience.
    if (typeof window.applyArtifactPanelForCurrentChat === 'function') {
        try { window.applyArtifactPanelForCurrentChat(); } catch (e) { /* swallow */ }
    }
    // Persist to server-side session state (shared state sync across windows)
    fetch('/api/ide/state', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ chat: filename }) }).catch(function () { });

    currentHistoryLength = 0;  // Reset to force re-render
    chatHistory.innerHTML = '';  // Clear UI
    lastHistory = [];
    window.lastHistory = [];

    // BUG 26 FIX: Sync chat selector dropdown after legacy switch
    var _sel2 = document.getElementById('chat-selector');
    if (_sel2) _sel2.value = filename;

    // Phase 24: Show loading skeleton during chat transition
    if (window.ScrollManager) window.ScrollManager.showSkeleton();

    // Reset fingerprint + force poll to bypass streaming guard
    if (typeof lastHistoryFingerprint !== 'undefined') lastHistoryFingerprint = null;
    if (typeof window.lastHistoryFingerprint !== 'undefined') window.lastHistoryFingerprint = null;
    await pollHistory(true);  // Load new chat history

    // T1.6 RC2a: Refresh Context Wheel for new chat with correct model
    if (typeof refreshContextWheel === 'function') refreshContextWheel(true);
    await syncChatHostAndHeartbeatMode();

    // Sprint 12.6 Slice 9 -- after every chat switch, refresh the
    // provenance pill against the new active chat. Chats that are not
    // forks resolve to an empty pill host (pill component owns the no-op
    // path); fork chats render the clickable or degraded variant per
    // spec section 5.2. The refresh is fire-and-forget; a pill failure
    // does not stall or reverse the switch.
    if (typeof window !== 'undefined' && window.ProvenancePill &&
        typeof window.ProvenancePill.refresh === 'function') {
        window.ProvenancePill.refresh(filename, {
            availableChats: Array.isArray(window.availableChats) ? window.availableChats : [],
            onNavigate: function (parentId) {
                if (typeof window.switchChat === 'function') window.switchChat(parentId);
            },
        }).catch(function () { /* swallow */ });
    }
}

// Create a new chat
// Phase 34: Smart Chat Creation with Atomic Switching
async function createNewChat(requestedName) {
    if (isShellMode && window.HyperRelayApp && typeof window.HyperRelayApp.createChat === 'function') {
        await window.HyperRelayApp.createChat(requestedName);
        if (typeof window.currentChat === 'string') currentChat = window.currentChat;
        // Refresh context wheel AFTER local currentChat is synced (closure reads local var)
        if (typeof refreshContextWheel === 'function') refreshContextWheel(true);
        await syncChatHostAndHeartbeatMode();
        return;
    }
    // PHASE 35.7: Use unified abort function
    abortAllStreams({ silent: true, source: 'CREATE-CHAT' });

    // A phone strip passes a generated name so the person is not blocked by
    // window.prompt. Non-strings and whitespace still fall through to prompt
    // (the desktop header button's path).
    var fromCaller = (typeof requestedName === 'string') ? requestedName.trim() : '';
    const name = fromCaller || prompt('Enter name for new chat:');
    if (!name || !name.trim()) return;

    try {
        const response = await fetch('/api/chats', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: name.trim() })
        });

        if (response.ok) {
            const data = await response.json();
            console.log("[UI] Backend response:", data);

            // --- CRITICAL FIX: ATOMIC SWITCH ---

            // 1. Force Global Variable Update IMMEDIATELY
            _setCurrentChat(data.file);  // Backend returns 'file' not 'filename'
            console.log("[UI] Force-switched currentChat to:", currentChat);

            if (!currentChat) {
                throw new Error("Backend did not return a valid filename");
            }

            // HOTFIX 2026-05-22 (pi): sync server-side bridge state + localStorage
            // to the new chat IMMEDIATELY so any subsequent bridge_state_delta
            // broadcast (control_plane.apply_state_patch emits one on every patch)
            // reports the new chat, not the stale prior chat. Without this, the
            // remote-state-sync._applyRemoteState handler sees
            // ideChat=NEW != remoteChat=OLD and calls switchChat(OLD), producing
            // the new-chat -> old-chat -> new-chat flap the user reported. The
            // same protection applies to renameCurrentChat and openForkChat below.
            try { localStorage.setItem('hr.lastChat', currentChat); } catch (e) {}
            fetch('/api/ide/state', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ chat: currentChat }),
            }).catch(function () { /* fire-and-forget per switchChat convention */ });

            // 2. Clear View Immediately (Visual Feedback)
            document.getElementById('chat-history').innerHTML = '';

            // Phase 24: Show loading skeleton during chat transition
            if (window.ScrollManager) window.ScrollManager.showSkeleton();

            // 3. Refresh Sidebar List (Await this so it populates the dropdown)
            await loadChatList();
            console.log("[UI] Chat list refreshed");

            // 4. Force Dropdown UI to match Variable
            const selector = document.getElementById('chat-selector');
            if (selector) {
                selector.value = currentChat;
                console.log("[UI] Dropdown updated to:", selector.value);
            } else {
                console.error("[UI] Chat selector element not found!");
            }

            // 5. Reload History (To confirm clean slate) — force poll to bypass streaming guard
            if (typeof lastHistoryFingerprint !== 'undefined') lastHistoryFingerprint = null;
            if (typeof window.lastHistoryFingerprint !== 'undefined') window.lastHistoryFingerprint = null;
            await pollHistory(true);
            console.log("[UI] History reloaded for new chat");

            // 6. T1.6 RC2a: Refresh Context Wheel for new empty chat
            if (typeof refreshContextWheel === 'function') refreshContextWheel(true);
            await syncChatHostAndHeartbeatMode();

            // 7. User Focus
            showToast(`✅ Created & Switched to: ${name}`, 'success');
            const input = document.getElementById('prompt-input');
            if (input) input.focus();

        } else {
            const error = await response.json();
            if (typeof showToast === 'function') showToast('Failed to create chat: ' + (error.error || 'Unknown error'), 'error');
        }
    } catch (error) {
        console.error('[UI] Chat creation error:', error);
        if (typeof showToast === 'function') showToast('Failed to create chat: ' + error.message, 'error');
    }
}

// Rename current chat
async function renameCurrentChat() {
    if (isShellMode && window.HyperRelayApp && typeof window.HyperRelayApp.renameCurrentChat === 'function') {
        await window.HyperRelayApp.renameCurrentChat();
        if (typeof window.currentChat === 'string') currentChat = window.currentChat;
        if (typeof refreshContextWheel === 'function') refreshContextWheel(true);
        await syncChatHostAndHeartbeatMode();
        return;
    }
    if (currentChat === 'default.json') {
        if (typeof showToast === 'function') showToast('Cannot rename the default chat', 'warning');
        return;
    }

    const currentName = currentChat.replace('.json', '');
    const newName = prompt('Enter new name for chat:', currentName);
    if (!newName || !newName.trim() || newName.trim() === currentName) return;

    try {
        const response = await fetch('/api/chats/rename', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ oldName: currentChat, newName: newName.trim() })
        });

        if (response.ok) {
            const data = await response.json();
            _setCurrentChat(data.filename);
            // HOTFIX 2026-05-22 (pi): server-side bridge state sync + localStorage
            // pin, same rationale as createNewChat above. Prevents post-rename
            // bridge_state_delta from reverting to the stale prior chat filename.
            try { localStorage.setItem('hr.lastChat', currentChat); } catch (e) {}
            fetch('/api/ide/state', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ chat: currentChat }),
            }).catch(function () { });
            await loadChatList();
            await syncChatHostAndHeartbeatMode();
        } else {
            const error = await response.json();
            if (typeof showToast === 'function') showToast('Failed to rename chat: ' + (error.error || 'Unknown error'), 'error');
        }
    } catch (error) {
        if (typeof showToast === 'function') showToast('Failed to rename chat: ' + error.message, 'error');
    }
}

// Delete current chat
async function deleteCurrentChat() {
    if (isShellMode && window.HyperRelayApp && typeof window.HyperRelayApp.deleteCurrentChat === 'function') {
        await window.HyperRelayApp.deleteCurrentChat();
        if (typeof window.currentChat === 'string') currentChat = window.currentChat;
        if (typeof refreshContextWheel === 'function') refreshContextWheel(true);
        await syncChatHostAndHeartbeatMode();
        return;
    }
    if (currentChat === 'default.json') {
        if (typeof showToast === 'function') showToast('Cannot delete the default chat', 'warning');
        return;
    }

    if (!confirm(`Confirm deletion of "${currentChat.replace('.json', '')}".\n\nThis cannot be undone.`)) {
        return;
    }

    try {
        const response = await fetch('/api/chats/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: currentChat })
        });

        if (response.ok) {
            _setCurrentChat('default.json');
            // HOTFIX 2026-05-22 (pi): server-side bridge state sync + localStorage
            // pin, same rationale as createNewChat above. Prevents post-delete
            // bridge_state_delta from reverting to the just-deleted chat filename.
            try { localStorage.setItem('hr.lastChat', currentChat); } catch (e) {}
            fetch('/api/ide/state', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ chat: currentChat }),
            }).catch(function () { });
            currentHistoryLength = 0;
            chatHistory.innerHTML = '';
            lastHistory = [];
            window.lastHistory = [];
            await loadChatList();
            await pollHistory();
            // T1.6 RC2a: Refresh Context Wheel after delete (now on default.json)
            if (typeof refreshContextWheel === 'function') refreshContextWheel(true);
            await syncChatHostAndHeartbeatMode();
        } else {
            const error = await response.json();
            if (typeof showToast === 'function') showToast('Failed to delete chat: ' + (error.error || 'Unknown error'), 'error');
        }
    } catch (error) {
        if (typeof showToast === 'function') showToast('Failed to delete chat: ' + error.message, 'error');
    }
}




// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.loadChatList = loadChatList;
window.switchChat = switchChat;
window.createNewChat = createNewChat;
window.renameCurrentChat = renameCurrentChat;
window.deleteCurrentChat = deleteCurrentChat;
// Sprint 12.6 Slice 9: revert_service.executeFork calls this to
// complete the post-fork auto-switch + prompt-input seed + pill refresh.
window.openForkChat = openForkChat;

// ================================================================
// EXPORTS
// ================================================================
export { loadChatList, switchChat, createNewChat, renameCurrentChat, deleteCurrentChat, openForkChat };
