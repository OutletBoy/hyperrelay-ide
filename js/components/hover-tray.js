/*
 * Sprint 12.7 Phase 2 -- C3 Hover-Tray
 * Canonical message affordance. Replaces MEP / MCC / MRT.
 * Per universal-ui-spec-completeness: Success Feedback contract for Copy + Regenerate.
 *
 * Sprint 12.7 HOTFIX-epsilon (LA directive 2026-05-21): position-aware action set.
 *   - User msg: [copy, more]
 *   - Streaming AI: [stop, more]
 *   - AI msg base: [copy]
 *   - AI msg + isLastAi: append [regenerate]
 *   - AI msg + (isHandoffTarget OR hasActionCards): append [more]
 *
 * "isLastAi"        -- this turn is the last data-role="assistant" chat-turn under
 *                      #chat-history.
 * "isHandoffTarget" -- the prev chat-turn sibling has data-role="assistant" (i.e.,
 *                      this AI msg followed ANOTHER AI msg, not a user msg). Rationale:
 *                      reverting an AI msg only makes sense in handoff chains; if the
 *                      prev sibling is a user msg, the user can just revert their own
 *                      msg above. Direct user-responses therefore collapse to [copy]
 *                      (+ regenerate if last).
 *
 * Trays are rebuilt when classification changes. The classification key is cached
 * on `turn.dataset.htClassKey`; a rebuild walk runs on every chat-history mutation
 * (RAF-coalesced) and skips turns whose key is unchanged -- preserving in-flight
 * success-flash state on stable turns.
 */
(function () {
    'use strict';

    const ICONS = {
        copy: '<svg viewBox="0 0 24 24"><rect x="8" y="8" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>',
        check: '<svg viewBox="0 0 24 24"><polyline points="20 6 9 17 4 12"/></svg>',
        cross: '<svg viewBox="0 0 24 24"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
        regenerate: '<svg viewBox="0 0 24 24"><path d="M3 12a9 9 0 1 1 3 6.7"/><path d="M3 21v-6h6"/></svg>',
        stop: '<svg viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="1"/></svg>',
        more: '<svg viewBox="0 0 24 24"><circle cx="12" cy="6" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="12" cy="18" r="1"/></svg>',
    };

    const SUCCESS_DURATION = 1200; // ms; spec sec 3 of universal-ui-spec-completeness recommends 800-1500ms
    const STOP_DURATION = 800;

    // Section 5.9-c (copy fidelity, LA-reported 2026-07-05): the hover-tray
    // copy icon is the CANONICAL, currently-visible copy affordance (see
    // docs/LLM_HYPERRELAY_USE_GUIDE/selectors/chat.md -- the legacy
    // message-copy-clipboard.js pill's CSS was retired in Sprint 12.7 C3b,
    // leaving it invisible). Its previous mechanism read `.chat-body.
    // innerText`. Unlike .textContent, .innerText is LAYOUT-DEPENDENT: it
    // reflects only what is actually rendered on screen, so text that is
    // visually clipped by CSS overflow:hidden (js/components/chat-render.js
    // applyUserBubbleCollapse + js/components/user-bubble.css .user-text{
    // overflow:hidden; max-height:...} for the 6-line auto-collapse of long
    // user messages) is silently EXCLUDED from the copied text -- even
    // though the user can expand the bubble and see it. If an @-mention
    // (or any content) falls inside the collapsed region, hover-copy drops
    // it without any error or indication. Reconstructing via an explicit,
    // layout-INDEPENDENT DOM walk -- which also carries the same data-*
    // attribute reconstruction as message-copy-clipboard.js for @-mention
    // chips (data-file) and AI markdown file-reference links (.file-ref,
    // data-filepath/data-line, whose visible label truncates for deep
    // paths via js/ui/file-references.js _truncateDisplay) -- removes the
    // dependency on rendered layout state entirely. Block-level tags
    // (produced by marked.js for AI markdown: paragraphs, list items,
    // headers, blockquotes, code blocks, table rows) get a newline
    // separator on the way out, preserving the paragraph/list spacing
    // .innerText provided for free; <br> (the common case inside a single
    // paragraph, since format-pipeline.js configures marked with
    // breaks:true) is handled directly.
    const _BLOCK_TAGS = {
        P: 1, DIV: 1, LI: 1, BLOCKQUOTE: 1, PRE: 1, TR: 1,
        H1: 1, H2: 1, H3: 1, H4: 1, H5: 1, H6: 1,
    };

    function _extractMessageText(root, inPre) {
        if (!root || !root.childNodes) {
            // Defensive fallback for a node shape without a real childNodes
            // list (e.g. a minimal test double that only stubs textContent).
            return (root && root.textContent) || '';
        }
        let out = '';
        const nodes = root.childNodes;
        for (let i = 0; i < nodes.length; i += 1) {
            const node = nodes[i];
            if (node.nodeType === Node.TEXT_NODE) {
                const t = node.textContent || '';
                // Markup-indentation guard (LA-reported 2026-07-24): a text
                // node that is PURE whitespace AND contains a newline is
                // template/wrapper indentation, not content -- real
                // inter-word spaces carry no newline, and real line breaks
                // ride <br> or block tags. EXCEPT inside <pre>, where
                // whitespace-only nodes between syntax-highlight spans are
                // genuine code formatting and must survive.
                if (!inPre && /\n/.test(t) && !/\S/.test(t)) continue;
                out += t;
            } else if (node.nodeName === 'BR') {
                out += '\n';
            } else if (node.getAttribute && node.getAttribute('data-copy-exclude') !== null) {
                // UI chrome opted out of copy (the user-bubble expand
                // affordance, and any future in-bubble control that stamps
                // data-copy-exclude at creation). Skipped wholesale.
            } else if (node.getAttribute && node.getAttribute('data-file')) {
                out += '@' + node.getAttribute('data-file');
            } else if (node.classList && node.classList.contains('file-ref')) {
                const filepath = node.getAttribute('data-filepath') || '';
                const line = node.getAttribute('data-line');
                out += line ? (filepath + ':' + line) : filepath;
            } else if (node.nodeType === 1) {
                const inner = _extractMessageText(node, inPre || node.nodeName === 'PRE');
                out += inner;
                // Separator, not terminator: skip when this is the last node
                // at this level so the overall result never picks up a
                // trailing newline just because the message happened to end
                // on a block-level tag.
                const isLastNode = (i === nodes.length - 1);
                if (_BLOCK_TAGS[node.nodeName] && inner && !isLastNode && !/\n$/.test(out)) out += '\n';
            }
        }
        return out;
    }

    function _announce(tray, text) {
        let region = tray.querySelector('.hover-tray-announce');
        if (!region) {
            region = document.createElement('span');
            region.className = 'hover-tray-announce';
            region.setAttribute('aria-live', 'polite');
            region.setAttribute('aria-atomic', 'true');
            tray.appendChild(region);
        }
        // Clear and re-set to force re-announce
        region.textContent = '';
        setTimeout(function () { region.textContent = text; }, 50);
    }

    function _flashSuccess(btn, tray, message, duration, originalIcon) {
        btn.setAttribute('data-state', 'success');
        btn.innerHTML = ICONS.check;
        _announce(tray, message);
        setTimeout(function () {
            btn.removeAttribute('data-state');
            btn.innerHTML = originalIcon;
        }, duration);
    }

    function _flashError(btn, tray, message, originalIcon) {
        btn.setAttribute('data-state', 'error');
        btn.innerHTML = ICONS.cross;
        _announce(tray, message);
        console.warn('[hover-tray]', message);
        setTimeout(function () {
            btn.removeAttribute('data-state');
            btn.innerHTML = originalIcon;
        }, SUCCESS_DURATION);
    }

    function _setLoading(btn, message, tray) {
        btn.setAttribute('data-state', 'loading');
        _announce(tray, message);
    }

    function _clearLoading(btn, originalIcon) {
        btn.removeAttribute('data-state');
        btn.innerHTML = originalIcon;
    }

    function _makeButton(actionName, ariaLabel, iconKey) {
        const btn = document.createElement('button');
        btn.className = 'hover-icon';
        btn.setAttribute('type', 'button');
        btn.setAttribute('data-action', actionName);
        btn.setAttribute('aria-label', ariaLabel);
        btn.innerHTML = ICONS[iconKey];
        return btn;
    }

    // ----- Classification (LA directive 2026-05-21) ------------------------
    function _findPrevTurn(turn) {
        let cur = turn.previousElementSibling;
        while (cur) {
            if (cur.classList && cur.classList.contains('chat-turn')) return cur;
            cur = cur.previousElementSibling;
        }
        return null;
    }

    function _classifyTurn(turn, chatContainer) {
        const role = turn.getAttribute('data-role') || '';
        // data-streaming attribute is set on .chat-rail by buildTurnShell; the
        // .streaming-cursor descendant is the legacy marker. Cover both so
        // streaming detection works across HOTFIX-beta2 / beta3 markup variants.
        const isStreaming = !!(
            turn.querySelector('.streaming-cursor') ||
            turn.querySelector('[data-streaming="true"]')
        );
        // 2026-07-26 ghost-selector fix: shared predicate in
        // js/components/turn-revert-scope.js (see that module's header). This
        // feeds ctx.key only -- the tray's own action set no longer depends on
        // it -- but the key must still flip when a turn gains or loses
        // revertable work, because that is what changes the kebab's contents.
        const scope = (typeof window !== 'undefined' && window.TurnRevertScope) || null;
        const hasActionCards = !!(scope && scope.turnHasRevertableWork(turn));

        // isLastAi: only true for assistant turns that are the chronologically
        // last assistant chat-turn under #chat-history.
        let isLastAi = false;
        if (role === 'assistant' && chatContainer) {
            const all = chatContainer.querySelectorAll('.chat-turn[data-role="assistant"]');
            if (all.length > 0 && all[all.length - 1] === turn) isLastAi = true;
        }

        // isHandoffTarget: prev chat-turn sibling is also assistant.
        // isOrphaned: AI message with no preceding chat-turn (first in chat,
        // e.g. after interrupt + revert leaves a partial response). Orphaned
        // AI messages need the kebab (more) so the user can revert/delete them.
        const prev = _findPrevTurn(turn);
        const prevRole = prev ? (prev.getAttribute('data-role') || '') : '';
        const isOrphaned = (role === 'assistant' && !prev);
        const isHandoffTarget = (role === 'assistant' && prevRole === 'assistant') || isOrphaned;

        const ctx = { role, isStreaming, hasActionCards, isLastAi, isHandoffTarget };
        ctx.key = [role, isStreaming ? 1 : 0, hasActionCards ? 1 : 0, isLastAi ? 1 : 0, isHandoffTarget ? 1 : 0].join('|');
        return ctx;
    }

    function _actionsFor(ctx) {
        return (window.MessageActions && typeof window.MessageActions.trayActionsFor === 'function')
            ? window.MessageActions.trayActionsFor(ctx)
            : [];
    }

    // ----- Tray construction -----------------------------------------------
    function _buildTrayWithActions(turn, actions) {
        // Sprint 12.7 HOTFIX-kappa (LA directive 2026-05-22): skip tray
        // creation entirely when no actions are present (streaming AI
        // message, etc.). Prevents empty-tray DOM artifact + matches the
        // intent that during streaming the composer-position stop button
        // is the sole affordance; no hover-tray on the streaming message.
        if (!actions || actions.length === 0) return;
        const tray = document.createElement('div');
        tray.className = 'hover-tray';
        tray.setAttribute('role', 'toolbar');
        tray.setAttribute('aria-label', 'Message actions');

        actions.forEach(function (action) {
            let btn;
            switch (action) {
                case 'copy':
                    btn = _makeButton('copy', 'Copy message', 'copy');
                    btn.addEventListener('click', function () {
                        const original = ICONS.copy;
                        copyTurn(turn).then(
                            function () { _flashSuccess(btn, tray, 'Copied to clipboard.', SUCCESS_DURATION, original); },
                            function () { _flashError(btn, tray, 'Copy failed.', original); }
                        );
                    });
                    break;
                case 'regenerate':
                    btn = _makeButton('regenerate', 'Regenerate response', 'regenerate');
                    btn.addEventListener('click', function () {
                        const original = ICONS.regenerate;
                        _setLoading(btn, 'Regenerating response.', tray);
                        const msgId = turn.getAttribute('data-msg-id');
                        if (typeof window.regenerateMessage === 'function') {
                            try {
                                const result = window.regenerateMessage(msgId);
                                document.addEventListener('hr:regenerationComplete', function clear() {
                                    _clearLoading(btn, original);
                                    document.removeEventListener('hr:regenerationComplete', clear);
                                });
                                if (result && result.then) {
                                    result.then(
                                        function () { _clearLoading(btn, original); },
                                        function () { _flashError(btn, tray, 'Regeneration failed.', original); }
                                    );
                                }
                            } catch (err) {
                                _flashError(btn, tray, 'Regeneration failed.', original);
                            }
                        } else {
                            _flashError(btn, tray, 'Regenerate handler not available.', original);
                        }
                    });
                    break;
                case 'stop':
                    btn = _makeButton('stop', 'Stop generation', 'stop');
                    btn.addEventListener('click', function () {
                        const original = ICONS.stop;
                        if (typeof window.stopGeneration === 'function') {
                            window.stopGeneration();
                            _flashSuccess(btn, tray, 'Stopped generation.', STOP_DURATION, original);
                        }
                    });
                    break;
                case 'more':
                    btn = _makeButton('more', 'More actions', 'more');
                    btn.addEventListener('click', function (e) {
                        e.stopPropagation();
                        if (window.KebabMenu && typeof window.KebabMenu.open === 'function') {
                            window.KebabMenu.open(btn, turn);
                        }
                    });
                    break;
            }
            if (btn) tray.appendChild(btn);
        });

        turn.appendChild(tray);
    }

    // ----- Rebuild orchestration -------------------------------------------
    function _rebuildOrSkip(turn, chatContainer) {
        const ctx = _classifyTurn(turn, chatContainer);
        if (turn.dataset.htClassKey === ctx.key) return;  // unchanged -- preserve flash state
        const existing = turn.querySelector('.hover-tray');
        if (existing) existing.remove();
        _buildTrayWithActions(turn, _actionsFor(ctx));
        turn.dataset.htClassKey = ctx.key;
    }

    // Back-compat: window.HoverTray.buildTrayForTurn is a public surface. Route
    // to _rebuildOrSkip which is idempotent (no-op when classification hasn't
    // changed since last build) and handles mount + reclassify uniformly.
    function buildTrayForTurn(turn) {
        const root = document.getElementById('chat-history');
        _rebuildOrSkip(turn, root);
    }

    let pendingFrame = null;
    function _scheduleRebuildAll() {
        if (pendingFrame) return;
        pendingFrame = (typeof requestAnimationFrame === 'function')
            ? requestAnimationFrame(_runRebuildAll)
            : setTimeout(_runRebuildAll, 0);
    }
    function _runRebuildAll() {
        pendingFrame = null;
        const root = document.getElementById('chat-history');
        if (!root) return;
        root.querySelectorAll('.chat-turn').forEach(function (turn) {
            _rebuildOrSkip(turn, root);
        });
    }

    function copyTurn(turn) {
        const body = turn.querySelector('.chat-body');
        // trim(): edge whitespace on a whole-message copy is always wrapper
        // artifact, never content (interior spacing is untouched).
        const text = body ? _extractMessageText(body).trim() : '';
        if (navigator.clipboard && navigator.clipboard.writeText) {
            return navigator.clipboard.writeText(text);
        }
        return Promise.reject(new Error('Clipboard not available.'));
    }

    window.HoverTray = {
        buildTrayForTurn: buildTrayForTurn,
        classifyTurn: _classifyTurn,
        actionsFor: _actionsFor,
        copyTurn: copyTurn,
    };

    // Auto-mount + reclassify on every chat-history mutation. The observer
    // watches childList (new/removed turns) AND data-streaming attribute
    // changes (so trays flip from [stop, more] to [copy, regenerate, more]
    // when streaming finalizes). RAF-coalesced so rapid mutation bursts
    // (e.g., streaming token append) don't trigger thrashing rebuilds.
    const observer = new MutationObserver(function (mutations) {
        let touched = false;
        for (let i = 0; i < mutations.length; i += 1) {
            const m = mutations[i];
            if (m.type === 'attributes') { touched = true; break; }
            if (m.type === 'childList') {
                // Scan added + removed for chat-turn relevance.
                const lists = [m.addedNodes, m.removedNodes];
                for (let l = 0; l < lists.length && !touched; l += 1) {
                    const nodes = lists[l];
                    for (let n = 0; n < nodes.length; n += 1) {
                        const node = nodes[n];
                        if (node && node.nodeType === 1) {
                            if (node.classList && node.classList.contains('chat-turn')) { touched = true; break; }
                            if (node.querySelector && node.querySelector('.chat-turn')) { touched = true; break; }
                            // Also rebuild when a result card is added/removed
                            // inside an existing chat-turn (classification flip).
                            // 2026-07-26: was `.action-card`, a class no renderer
                            // emits -- so a card landing mid-stream never
                            // triggered the reclassify. Shared node test now.
                            const _scope = (typeof window !== 'undefined' && window.TurnRevertScope) || null;
                            if (_scope && _scope.isMutationCardNode(node)) { touched = true; break; }
                        }
                    }
                }
                if (touched) break;
            }
        }
        if (touched) _scheduleRebuildAll();
    });

    document.addEventListener('DOMContentLoaded', function () {
        const root = document.getElementById('chat-history');
        if (root) {
            observer.observe(root, {
                childList: true,
                subtree: true,
                attributes: true,
                attributeFilter: ['data-streaming'],
            });
            // Mount + classify on any pre-existing turns.
            _scheduleRebuildAll();
        }
    });
})();
