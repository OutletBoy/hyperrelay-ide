/*
 * Sprint 12.7 Phase 2 -- C4 Kebab Menu
 * DESIGN-SPEC.md Section 9
 * Auto-builds menu items per-turn from MENU_DEFS based on turn content.
 */
(function () {
    'use strict';

    // Sprint 12.7 HOTFIX-delta (LA directive 2026-05-21):
    //   1. OG Revert primary pill retired -> og_revert action lives in kebab
    //      (user + AI + action-card variants).
    //   2. Edit retired for IDE context (no longer needed).
    //   3. Copy + Regenerate dropped from kebab -- they remain as hover-tray
    //      icon buttons (no duplicate affordances).
    //   4. Fork split into two variants:
    //        - 'fork'            -- branch the conversation only
    //        - 'fork_and_revert' -- branch + revert file edits (Sprint 12.6
    //                                Slice 10 fork_and_rewind operation)
    const MENU_DEFS = window.MessageActions.MENU_DEFS;

    let openMenu = null;

    // Sprint 12.7 HOTFIX-epsilon (LA directive 2026-05-21), then
    // pf7-replyactions 2026-09-18 (~2:3x PM, decision 8 final):
    // Conversation-scope Revert and Fork used to be gated on handoff
    // context so a direct user-response offered none. That hid the
    // rewind door on the everyday reply. Every AI message now offers
    // rewind and fork at ITS OWN index; Fork and rewind stays on user
    // messages and handoff heads only. The per-turn file revert
    // ("Revert this change") is still shown when the turn holds live
    // file-diff cards (turnHasRevertableWork).
    // 2026-07-26 ghost-selector fix: every "does this turn contain revertable
    // work?" question resolves through the shared predicate in
    // js/components/turn-revert-scope.js. The four consumers that each asked it
    // independently -- this function, the delete branch below, and the two
    // sites in hover-tray.js -- had drifted onto `.action-card`, a class no
    // renderer emits, which made "Revert this change" unreachable on every turn.
    function _scope() {
        return (typeof window !== 'undefined' && window.TurnRevertScope) || null;
    }

    function _menuItemsFor(turn) {
        return window.MessageActions.kebabItemsFor(turn);
    }

    // Walk #chat-history to determine the chronological index of the given turn.
    // revertService.previewRewind + previewForkAndRewind both accept a
    // messageIndex (the chronological position within .chat-message siblings).
    // Mirrors the walk in message-affordances.js computeMessageIndex.
    function _computeMessageIndex(turn) {
        const chatContainer = document.getElementById('chat-history');
        if (!chatContainer || !turn) return -1;
        const all = chatContainer.querySelectorAll('.chat-message');
        for (let i = 0; i < all.length; i += 1) {
            if (all[i] === turn) return i;
        }
        return -1;
    }

    function open(anchor, turn) {
        close();
        const items = _menuItemsFor(turn);
        const menu = document.createElement('div');
        menu.className = 'kebab-menu';
        menu.setAttribute('role', 'menu');
        menu.setAttribute('data-open', 'true');

        items.forEach(function (key) {
            const def = MENU_DEFS[key];
            if (!def) return;
            if (def.separator) {
                const sep = document.createElement('div');
                sep.className = 'kebab-separator';
                menu.appendChild(sep);
                return;
            }
            const btn = document.createElement('button');
            btn.className = 'kebab-menuitem';
            btn.setAttribute('role', 'menuitem');
            btn.setAttribute('type', 'button');
            btn.setAttribute('data-action', def.action);
            if (def.tone) {
                btn.setAttribute('data-tone', def.tone);
                if (def.tone === 'destructive') {
                    btn.setAttribute('aria-label', def.label + ' (destructive)');
                }
            }

            const labelSpan = document.createElement('span');
            labelSpan.textContent = def.label;
            btn.appendChild(labelSpan);

            if (def.shortcut) {
                const hint = document.createElement('span');
                hint.className = 'kbd-hint';
                hint.textContent = def.shortcut;
                btn.appendChild(hint);
            }

            btn.addEventListener('click', function (e) {
                e.stopPropagation();
                _activate(def.action, turn);
                close();
            });

            menu.appendChild(btn);
        });

        document.body.appendChild(menu);

        // Position relative to anchor
        const rect = anchor.getBoundingClientRect();
        const menuRect = menu.getBoundingClientRect();
        let top = rect.bottom + window.scrollY + 4;
        let left = rect.right + window.scrollX - menuRect.width;
        if (left < 8) left = 8;
        if (top + menuRect.height > window.innerHeight + window.scrollY - 8) {
            top = rect.top + window.scrollY - menuRect.height - 4;
        }
        menu.style.top = top + 'px';
        menu.style.left = left + 'px';

        openMenu = menu;

        // Focus first item
        const firstItem = menu.querySelector('.kebab-menuitem');
        if (firstItem) firstItem.focus();

        // Keyboard nav
        menu.addEventListener('keydown', function (e) {
            const items = Array.from(menu.querySelectorAll('.kebab-menuitem'));
            const idx = items.indexOf(document.activeElement);
            if (e.key === 'ArrowDown') {
                e.preventDefault();
                items[(idx + 1) % items.length].focus();
            } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                items[(idx - 1 + items.length) % items.length].focus();
            } else if (e.key === 'Escape') {
                close();
                anchor.focus();
            } else if (e.key === 'Enter') {
                e.preventDefault();
                const target = (idx >= 0 ? items[idx] : items[0]);
                if (target) target.click();
            }
        });
    }

    function close() {
        if (openMenu) {
            openMenu.remove();
            openMenu = null;
        }
    }

    function _activate(action, turn) {
        switch (action) {
            case 'fork': {
                // Sprint 12.7 HOTFIX-theta: kebab fork case was wired to
                // window.forkFromMessage which is not defined anywhere in
                // the codebase (the typeof === 'function' guard silently
                // no-op'd). Route to revertService.previewFork which is
                // the actual fork-only entry point at revert_service.js:342.
                // The service uses _resolveAnchorFromIndex to capture the
                // persistent message_id, so the DOM-walk index works
                // safely under BUG-3-prime (id-based resolution server-side).
                if (window.MessageActions && typeof window.MessageActions.forkRefusalReason === 'function') {
                    const refused = window.MessageActions.forkRefusalReason(turn);
                    if (refused) {
                        if (typeof window.showToast === 'function') window.showToast(refused, 'error');
                        break;
                    }
                }
                const idx = _computeMessageIndex(turn);
                if (idx >= 0 && window.revertService && typeof window.revertService.previewFork === 'function') {
                    window.revertService.previewFork(idx);
                }
                break;
            }
            case 'fork_and_revert': {
                // Sprint 12.7 HOTFIX-delta -- maps to fork_and_rewind operation
                // (Sprint 12.6 Slice 10) via revertService.previewForkAndRewind.
                // Endpoint: /api/engine-rebuild/revert/fork-and-rewind.
                const idx = _computeMessageIndex(turn);
                if (idx >= 0 && window.revertService && typeof window.revertService.previewForkAndRewind === 'function') {
                    window.revertService.previewForkAndRewind(idx);
                }
                break;
            }
            case 'og_revert': {
                // Sprint 12.7 HOTFIX-delta -- replaces the retired OG Revert
                // primary pill. revertService.previewRewind opens the rewind
                // preview modal for the selected message anchor (revert all
                // file edits up to this point in the chat).
                if (window.ChatSync && typeof window.ChatSync.isTurnInFlight === 'function'
                    && window.ChatSync.isTurnInFlight()) {
                    break;
                }
                const idx = _computeMessageIndex(turn);
                if (idx >= 0 && window.revertService && typeof window.revertService.previewRewind === 'function') {
                    window.revertService.previewRewind(idx);
                }
                break;
            }
            case 'stop':
                if (typeof window.stopGeneration === 'function') window.stopGeneration();
                break;
            case 'revert':
                if (typeof window.openRevertModalForTurn === 'function') {
                    window.openRevertModalForTurn(turn);
                }
                break;
            case 'delete_message': {
                const msgId = turn.getAttribute('data-msg-id');
                if (!msgId) break;
                const chatFile = (typeof window.currentChat === 'string' && window.currentChat.trim())
                    ? window.currentChat.trim()
                    : 'default.json';

                // 2026-07-26: the warning is tiered by what the turn PROVABLY
                // did. The prior check counted every `.trc-card`, so a turn
                // that only READ files told the user it "contains file edits"
                // -- a false claim on a destructive confirmation. Shell tools
                // land in the middle: they can change files and the backend
                // records those mutations, but the card cannot say whether any
                // file actually changed, so the copy does not assert that it did.
                const scope = _scope();
                const mutationTier = scope ? scope.turnMutationTier(turn) : 'possible';
                const hasWork = mutationTier !== 'none';
                const role = turn.getAttribute('data-role') || 'unknown';

                // Build M1 confirmation modal
                var bodyEl = document.createElement('div');
                bodyEl.style.cssText = 'font-size:13px;color:var(--zinc-300);line-height:1.6;';
                var p1 = document.createElement('p');
                p1.textContent = 'This will permanently remove this ' + role + ' message from the chat history.';
                bodyEl.appendChild(p1);
                if (hasWork) {
                    var warn = document.createElement('p');
                    warn.style.cssText = 'margin-top:8px;padding:8px 12px;background:var(--zinc-900);border:1px solid var(--rose-400);border-radius:4px;color:var(--rose-300);font-size:12px;';
                    // Approval-surface copy carries no load-bearing em dash: the
                    // sentence must still parse if the dash is stripped or
                    // mangled in transit (LA ruling 2026-07-26).
                    var warningText = (window.MessageActions && typeof window.MessageActions.mutationWarning === 'function')
                        ? window.MessageActions.mutationWarning(mutationTier)
                        : '';
                    warn.textContent = warningText || ((mutationTier === 'definite')
                        ? 'This response contains file edits. Deleting it makes those edits unrevertable. '
                          + 'You will not be able to undo the file changes from this message.'
                        : 'This response ran commands that can change files. If any files changed, '
                          + 'deleting it makes those changes unrevertable.');
                    bodyEl.appendChild(warn);
                }
                if (window.MessageActions && typeof window.MessageActions.heartbeatPinWarning === 'function') {
                    var pinText = window.MessageActions.heartbeatPinWarning(turn);
                    if (pinText) {
                        var pinWarn = document.createElement('p');
                        pinWarn.style.cssText = 'margin-top:8px;color:var(--amber-300);font-size:12px;';
                        pinWarn.textContent = pinText;
                        bodyEl.appendChild(pinWarn);
                    }
                }

                var footerEl = document.createElement('div');
                footerEl.style.cssText = 'display:flex;justify-content:flex-end;gap:8px;';
                var cancelBtn = document.createElement('button');
                cancelBtn.className = 'btn btn-sm';
                cancelBtn.textContent = 'Cancel';
                var deleteBtn = document.createElement('button');
                deleteBtn.className = 'btn btn-sm btn-destructive';
                deleteBtn.textContent = 'Delete';

                footerEl.appendChild(cancelBtn);
                footerEl.appendChild(deleteBtn);

                window.modalShell.open({
                    title: 'Delete message',
                    eyebrow: mutationTier === 'definite'
                        ? 'destructive · file edits become unrevertable'
                        : (mutationTier === 'possible'
                            ? 'destructive · file changes may become unrevertable'
                            : 'destructive'),
                    body: bodyEl,
                    footer: footerEl,
                    closeOnEsc: false,
                    closeOnScrim: false,
                });

                cancelBtn.addEventListener('click', function () { window.modalShell.close(); });
                // Esc to cancel
                var _escHandler = function (ev) {
                    if (ev.key === 'Escape') { window.modalShell.close(); document.removeEventListener('keydown', _escHandler, true); }
                };
                document.addEventListener('keydown', _escHandler, true);

                deleteBtn.addEventListener('click', function () {
                    window.modalShell.close();
                    document.removeEventListener('keydown', _escHandler, true);
                    fetch('/api/engine-rebuild/revert/delete-message', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ chat_file: chatFile, message_id: msgId }),
                    }).then(function (resp) {
                        return resp.json();
                    }).then(function (data) {
                        if (data && data.ok) {
                            if (typeof window.showToast === 'function') {
                                window.showToast('Message deleted.', 'success');
                            }
                            if (typeof window.pollHistory === 'function') {
                                window.pollHistory(true);
                            }
                        } else {
                            var errMsg = (data && data.error) || 'Delete failed.';
                            if (typeof window.showToast === 'function') {
                                window.showToast(errMsg, 'error');
                            }
                        }
                    }).catch(function () {
                        if (typeof window.showToast === 'function') {
                            window.showToast('Delete failed. Check the connection.', 'error');
                        }
                    });
                });
                break;
            }
        }
    }

    document.addEventListener('click', function (e) {
        if (openMenu && !openMenu.contains(e.target)) close();
    });

    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && openMenu) {
            close();
        }
    });

    window.KebabMenu = {
        open: open,
        close: close,
        itemsFor: _menuItemsFor,
        activate: _activate,
        MENU_DEFS: MENU_DEFS,
    };
})();
