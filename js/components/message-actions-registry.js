/*
 * Message-actions registry -- the ONE list of per-message actions.
 *
 * hover-tray.js (desktop copy), kebab-menu.js (desktop menu),
 * phone-message-actions.js (phone sheet), and message-actions.js (the shared
 * under-message row) all read this. A new action lands here, or it does not
 * ship. ADR-072: no hand-copied duplicate lists.
 *
 * PF-7: docs/PLANS/done/ide-phone/2026-09-18-pf7-phonelayout-actions-message-actions-visible-on-phone.md
 */
(function () {
    'use strict';

    var TRAY_DEFS = {
        copy:       { label: 'Copy',              action: 'copy' },
        regenerate: { label: 'Regenerate',        action: 'regenerate' },
        stop:       { label: 'Stop generation',   action: 'stop' },
        more:       { label: 'More actions',      action: 'more' }
    };

    var MENU_DEFS = {
        fork:            { label: 'Fork',                       shortcut: null,  tone: null,          action: 'fork' },
        fork_from_here:  { label: 'Fork from here',             shortcut: null,  tone: null,          action: 'fork' },
        fork_and_revert: { label: 'Fork and Revert',            shortcut: null,  tone: 'destructive', action: 'fork_and_revert' },
        og_revert:       { label: 'REVERT CHAT AND FILES',      shortcut: null,  tone: 'destructive', action: 'og_revert' },
        rewind_reply:    { label: 'Rewind to before this reply', shortcut: null, tone: 'destructive', action: 'og_revert' },
        stop:            { label: 'Stop generation',            shortcut: 'Esc', tone: null,          action: 'stop' },
        revert:          { label: 'Revert this change',         shortcut: null,  tone: 'destructive', action: 'revert' },
        delete_message:  { label: 'Delete message',             shortcut: null,  tone: 'destructive', action: 'delete_message' },
        sep:             { separator: true }
    };

    // Decision 4/7: the shared under-message row. Play is a reserved slot in
    // ROW_ORDER; it is not in ROW_DEFS until another slice calls
    // registerAction('play', ...).
    var ROW_ORDER = ['copy', 'play', 'fork', 'revert', 'more'];
    var ROW_DEFS = {
        copy:   { label: 'Copy',               action: 'copy',   icon: 'copy',   kind: 'write' },
        fork:   { label: 'Fork',               action: 'fork',   icon: 'fork',   kind: 'branch',      roles: ['user', 'assistant'] },
        revert: { label: 'Revert this change', action: 'revert', icon: 'revert', kind: 'destructive', roles: ['assistant'] },
        more:   { label: 'More',               action: 'more',   icon: 'more',   kind: 'overflow',    roles: ['user', 'assistant'] },
        stop:   { label: 'Stop generation',    action: 'stop',   icon: 'stop',   kind: 'write' }
    };

    // Decision 14: every role the server can write is named here. Anything
    // missing is DEFAULT-SAFE (Copy only) and fails the enumeration test.
    var CLASSIFIED_ROLES = {
        user: 'user',
        assistant: 'reply',
        system: 'notice',
        error: 'notice',
        tool: 'tool',
        function: 'tool',
        model: 'default_safe',
        lead: 'default_safe',
        ide_event: 'hidden',
        fork_provenance: 'hidden'
    };
    var COMPACTION_FORK_REASON = 'fork from the message before the compaction instead';
    var HEARTBEAT_PIN_WARNING = 'This message is pinned for Heartbeat; the pin is removed with it.';
    var MUTATION_WARNING_POSSIBLE = 'This response ran commands that can change files. If any files changed, '
        + 'deleting it makes those changes unrevertable.';
    var MUTATION_WARNING_DEFINITE = 'This response contains file edits. Deleting it makes those edits unrevertable. '
        + 'You will not be able to undo the file changes from this message.';

    function registerAction(id, def) {
        if (!id || !def) return;
        ROW_DEFS[id] = def;
    }

    function trayActionsFor(ctx) {
        ctx = ctx || {};
        if (ctx.role === 'user') return ['copy', 'more'];
        if (ctx.isStreaming) return [];
        var actions = ['copy'];
        if (ctx.isLastAi) actions.push('regenerate');
        actions.push('more');
        return actions;
    }

    function findPrevTurn(turn) {
        var cur = turn && turn.previousElementSibling;
        while (cur) {
            if (cur.classList && cur.classList.contains('chat-turn')) return cur;
            cur = cur.previousElementSibling;
        }
        return null;
    }

    function scope() {
        return (typeof window !== 'undefined' && window.TurnRevertScope) || null;
    }

    function isStreamingTurn(turn) {
        if (!turn || typeof turn.querySelector !== 'function') return false;
        if (turn.querySelector('.streaming-cursor') || turn.querySelector('[data-streaming="true"]')) return true;
        if (turn.querySelector('.tool-approval-card')) return true;
        if (turn.getAttribute && turn.getAttribute('data-pending-approval') === 'true') return true;
        return false;
    }

    function shouldRenderAsTurn(role) {
        return CLASSIFIED_ROLES[role] !== 'hidden';
    }

    function classifyTurn(turn) {
        if (!turn) return { role: '', kind: 'default_safe' };
        if (isStreamingTurn(turn)) {
            return { role: (turn.getAttribute && turn.getAttribute('data-role')) || '', kind: 'streaming' };
        }
        var role = (turn.getAttribute && turn.getAttribute('data-role')) || '';
        var kind = CLASSIFIED_ROLES[role];
        if (turn.getAttribute && turn.getAttribute('data-kind') === 'compaction') kind = 'compaction';
        if (!kind) kind = 'default_safe';
        return { role: role, kind: kind };
    }

    function forkRefusalReason(turn) {
        var cls = classifyTurn(turn);
        if (cls.kind === 'compaction') return COMPACTION_FORK_REASON;
        return null;
    }

    function mutationWarning(tier) {
        if (tier === 'definite') return MUTATION_WARNING_DEFINITE;
        if (tier === 'possible') return MUTATION_WARNING_POSSIBLE;
        return '';
    }

    function heartbeatPinWarning(turn) {
        if (turn && turn.getAttribute && turn.getAttribute('data-heartbeat-pinned') === 'true') {
            return HEARTBEAT_PIN_WARNING;
        }
        return '';
    }

    function kebabItemsFor(turn) {
        var cls = classifyTurn(turn);
        if (cls.kind === 'streaming') return ['stop'];
        if (cls.kind === 'user') return ['og_revert', 'fork', 'fork_and_revert', 'sep', 'delete_message'];
        if (cls.kind === 'notice') return ['delete_message'];
        if (cls.kind === 'tool' || cls.kind === 'default_safe' || cls.kind === 'hidden') return [];
        if (cls.kind === 'compaction') return ['rewind_reply', 'sep', 'delete_message'];

        var hasRevertableWork = !!(scope() && scope().turnHasRevertableWork(turn));
        // Decision 8 final: every AI message offers rewind and fork at itself.
        // Decision 10: Fork and rewind stays on user messages and handoff heads only.
        var prev = findPrevTurn(turn);
        var prevRole = prev ? (prev.getAttribute('data-role') || '') : '';
        var isOrphaned = !prev;
        var isHandoffTarget = prevRole === 'assistant' || isOrphaned;

        var items = ['rewind_reply', 'fork_from_here'];
        if (isHandoffTarget) items.push('fork_and_revert');
        if (hasRevertableWork) {
            items.push('sep', 'revert');
        }
        items.push('sep', 'delete_message');
        return items;
    }

    function rowRevertActionFor(turn) {
        var kebab = kebabItemsFor(turn) || [];
        if (kebab.indexOf('revert') !== -1) return 'revert';
        if (kebab.indexOf('rewind_reply') !== -1 || kebab.indexOf('og_revert') !== -1) {
            return 'og_revert';
        }
        return null;
    }

    function laterMessageCount(turn) {
        if (!turn) return 0;
        var n = 0;
        var cur = turn.nextElementSibling;
        while (cur) {
            if (cur.classList && cur.classList.contains('chat-message')) n += 1;
            cur = cur.nextElementSibling;
        }
        return n;
    }

    function rewindPreviewDeclaration(kind, laterCount) {
        var n = Number(laterCount);
        if (!Number.isFinite(n) || n < 0) n = 0;
        var laterBit = '';
        if (n === 1) laterBit = ' and the 1 message after it';
        else if (n > 1) laterBit = ' and the ' + n + ' messages after it';
        if (kind === 'reply') {
            if (n === 0) {
                return 'Rewind to before this reply. This reply will be removed. Your request stays in the chat.';
            }
            return 'Rewind to before this reply. This reply' + laterBit
                + ' will be removed. Your request stays in the chat.';
        }
        if (n === 0) {
            return 'Revert this message. Your message goes back into the composer so you can edit or resend it.';
        }
        return 'Revert this message' + laterBit
            + '. Your message goes back into the composer so you can edit or resend it.';
    }

    function sheetItemsFor(turn, chatContainer) {
        var items = [];
        var ctx = { role: '' };
        if (window.HoverTray && typeof window.HoverTray.classifyTurn === 'function') {
            ctx = window.HoverTray.classifyTurn(turn, chatContainer || document.getElementById('chat-history')) || ctx;
        } else {
            ctx.role = (turn && turn.getAttribute('data-role')) || '';
            ctx.isStreaming = !!(turn && (turn.querySelector('.streaming-cursor') || turn.querySelector('[data-streaming="true"]')));
        }
        (trayActionsFor(ctx) || []).forEach(function (action) {
            if (action === 'more') return;
            var def = TRAY_DEFS[action];
            if (!def) return;
            items.push({ action: def.action, label: def.label, tone: null });
        });
        if (ROW_DEFS.play && ctx.role === 'assistant' && !ctx.isStreaming) {
            var playDef = ROW_DEFS.play;
            var playItem = {
                action: playDef.action,
                label: (window.ReadAloud && typeof window.ReadAloud.isSpeaking === 'function'
                    && window.ReadAloud.isSpeaking(turn)) ? 'Stop' : playDef.label,
                tone: null
            };
            var copyAt = -1;
            for (var i = 0; i < items.length; i++) {
                if (items[i].action === 'copy') { copyAt = i; break; }
            }
            if (copyAt === -1) items.unshift(playItem);
            else items.splice(copyAt + 1, 0, playItem);
        }
        (kebabItemsFor(turn) || []).forEach(function (key) {
            var def = MENU_DEFS[key];
            if (!def || def.separator) return;
            items.push({ action: def.action, label: def.label, tone: def.tone || null });
        });
        return items;
    }

    function rowActionsFor(turn) {
        if (!turn) return [];
        var cls = classifyTurn(turn);
        if (cls.kind === 'streaming') return ['stop'];
        if (cls.kind === 'tool' || cls.kind === 'default_safe' || cls.kind === 'hidden') return ['copy'];
        if (cls.kind === 'notice') return ['copy', 'more'];
        var kebab = kebabItemsFor(turn) || [];
        var role = cls.role;
        var out = [];
        ROW_ORDER.forEach(function (id) {
            var def = ROW_DEFS[id];
            if (!def) return;
            if (def.roles && def.roles.length && def.roles.indexOf(role) === -1) return;
            if (id === 'play' && cls.kind === 'compaction') return;
            if (id === 'fork' && kebab.indexOf('fork') === -1 && kebab.indexOf('fork_from_here') === -1) return;
            if (id === 'revert') {
                var hasFileRevert = kebab.indexOf('revert') !== -1;
                var hasRewind = kebab.indexOf('og_revert') !== -1 || kebab.indexOf('rewind_reply') !== -1;
                if (!hasFileRevert && !hasRewind) return;
            }
            out.push(id);
        });
        return out;
    }

    window.MessageActions = {
        TRAY_DEFS: TRAY_DEFS,
        MENU_DEFS: MENU_DEFS,
        ROW_DEFS: ROW_DEFS,
        ROW_ORDER: ROW_ORDER,
        CLASSIFIED_ROLES: CLASSIFIED_ROLES,
        registerAction: registerAction,
        trayActionsFor: trayActionsFor,
        kebabItemsFor: kebabItemsFor,
        sheetItemsFor: sheetItemsFor,
        rowActionsFor: rowActionsFor,
        rowRevertActionFor: rowRevertActionFor,
        laterMessageCount: laterMessageCount,
        rewindPreviewDeclaration: rewindPreviewDeclaration,
        classifyTurn: classifyTurn,
        shouldRenderAsTurn: shouldRenderAsTurn,
        forkRefusalReason: forkRefusalReason,
        mutationWarning: mutationWarning,
        heartbeatPinWarning: heartbeatPinWarning
    };
})();
