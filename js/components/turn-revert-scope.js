/*
 * turn-revert-scope.js -- the ONE answer to "what work does this chat turn
 * contain, and can any of it be reverted?"
 *
 * WHY THIS MODULE EXISTS (2026-07-26, LA-hit bug)
 * -----------------------------------------------
 * Four consumers each asked that question independently and three of them
 * asked it of a class that no renderer has ever produced:
 *
 *   kebab-menu.js:51   `.action-card` -> gated "Revert this change"   [GHOST]
 *   hover-tray.js:194  `.action-card` -> tray classification key      [GHOST]
 *   hover-tray.js:387  `.action-card` -> observer rebuild trigger     [GHOST]
 *   kebab-menu.js:240  `.file-diff-card, .trc-card` -> delete warning [OVER-BROAD]
 *
 * `action-card` lives only in the non-shipping redesign mockup under
 * `Pinpals UI REDISGN IDEAS/`. The per-change revert item was therefore
 * unreachable on every turn, in both engines, from C4a (2026-05-20) until this
 * fix. The delete branch used the real classes but counted a read-only
 * file_read card as "file edits", so deleting a turn that only READ files
 * warned the user they were about to lose edits that never happened.
 *
 * One predicate, one module, four consumers -- so they cannot drift again.
 *
 * THE TWO QUESTIONS ARE NOT THE SAME QUESTION
 * -------------------------------------------
 * They are deliberately kept as two named predicates over one shared core,
 * because collapsing them into one is exactly how the over-broad delete
 * warning happened:
 *
 *   turnHasRevertableWork() -- is there something the revert machinery can
 *       ACTUALLY act on right now? Gates the "Revert this change" item. Only
 *       a live file-diff card qualifies: that is the sole per-file revert
 *       affordance that ships (see turn-revert-modal.js for what drives it).
 *
 *   turnMutationTier()      -- did this turn change files on disk? Gates the
 *       delete-message warning. Broader: a spent (reverted / stale) card still
 *       means edits happened, and a shell command may have changed files the
 *       DOM cannot see.
 *
 * EXCLUSIONS ARE DATA SAFETY, NOT TIDINESS
 * ----------------------------------------
 * A STALE card (`data-fdc-stale="true"`, set by app.js applyDiffCardStaleness)
 * is excluded from the revertable set. The transport behind the card revert is
 * POST /api/engine-rebuild/revert/last, which pops the LATEST EditLog record
 * for the (session, path) tuple -- so offering revert on an older card would
 * silently roll back a NEWER edit. That is the same hazard the file-diff card's
 * own stale guard blocks; honoring it here keeps the turn-level affordance from
 * routing around a per-card protection.
 *
 * A REVERTED card (`data-fdc-state="reverted"`) is excluded because its edit is
 * already undone.
 *
 * KNOWN LIMIT (stated, not papered over)
 * --------------------------------------
 * Shell tools (bash / powershell / repl) and sub-agents CAN mutate files -- the
 * backend records those mutations (server/engine_rebuild/tools/
 * bash_mutation_recorder.py) -- but they render a plain tool-result card with
 * no file-diff card, so there is no per-file affordance to drive. They raise
 * the delete warning to the "possible" tier and never offer a revert item. An
 * honest gap beats a revert button that cannot revert.
 */
(function () {
    'use strict';

    // Rendered by js/components/file-diff-card.js renderHtml (root carries both
    // `file-diff-card` and the `fdc-root` alias).
    var REVERTABLE_CARD_SELECTOR = '.file-diff-card';

    // Rendered by js/components/tool-result-card.js renderToolResultCardHtml.
    var TOOL_CARD_SELECTOR = '.trc-card';

    // Both card classes -- the surface a turn's file work can appear on.
    var MUTATION_CARD_SELECTOR = REVERTABLE_CARD_SELECTOR + ', ' + TOOL_CARD_SELECTOR;

    // Stamped on the tool-result card root at render time so the tool is
    // readable from the DOM without scraping the visible name text.
    var TOOL_NAME_ATTR = 'data-tool-name';

    // Tools whose whole purpose is mutating a file. Registered names come from
    // server/engine_rebuild/tools/*.py; the remaining entries are the
    // provider-normalization aliases tool-result-card.js already recognizes
    // when it decides to delegate to the file-diff renderer.
    var WRITE_EFFECT_TOOLS = [
        'file_edit', 'file_write', 'file_delete', 'notebook_edit',
        'role_write', 'soul_write',
        'edit_file', 'edit', 'write_file', 'write', 'create_file', 'patch_file',
    ];

    // Tools that execute arbitrary effects: they may or may not have touched a
    // file, and the rendered card cannot tell us which.
    var MAY_MUTATE_TOOLS = ['bash', 'powershell', 'repl', 'agent', 'mcp'];

    function _norm(name) {
        return String(name == null ? '' : name).toLowerCase().trim();
    }

    function isWriteEffectTool(name) {
        return WRITE_EFFECT_TOOLS.indexOf(_norm(name)) !== -1;
    }

    function mayMutateTool(name) {
        return MAY_MUTATE_TOOLS.indexOf(_norm(name)) !== -1;
    }

    function _hasClass(node, cls) {
        return !!(node && node.classList && typeof node.classList.contains === 'function'
            && node.classList.contains(cls));
    }

    function _queryAll(turn, selector) {
        if (!turn || typeof turn.querySelectorAll !== 'function') return [];
        var found = turn.querySelectorAll(selector);
        return found ? Array.prototype.slice.call(found) : [];
    }

    // Every file-diff card in the turn, spent ones included.
    function fileDiffCardsIn(turn) {
        return _queryAll(turn, REVERTABLE_CARD_SELECTOR);
    }

    // Only the cards a revert can still act on. See the exclusion rationale in
    // the module header -- both filters are data-safety, not cosmetics.
    function revertableCardsIn(turn) {
        return fileDiffCardsIn(turn).filter(function (card) {
            if (!card || typeof card.getAttribute !== 'function') return false;
            if (card.getAttribute('data-fdc-state') === 'reverted') return false;
            if (card.getAttribute('data-fdc-stale') === 'true') return false;
            return true;
        });
    }

    function turnHasRevertableWork(turn) {
        return revertableCardsIn(turn).length > 0;
    }

    // 'definite'  -- files were changed; the claim "this response contains file
    //                edits" is true.
    // 'possible'  -- a command ran that CAN change files; the DOM cannot say
    //                whether it did. Also covers a tool-result card rendered
    //                before this attribute existed (unknown tool -> assume the
    //                cautious tier rather than silently claiming nothing).
    // 'none'      -- read-only work only.
    function turnMutationTier(turn) {
        if (fileDiffCardsIn(turn).length > 0) return 'definite';
        var tier = 'none';
        _queryAll(turn, TOOL_CARD_SELECTOR).forEach(function (card) {
            if (!card || typeof card.getAttribute !== 'function') return;
            var tool = card.getAttribute(TOOL_NAME_ATTR);
            if (tool === null) { if (tier === 'none') tier = 'possible'; return; }
            if (isWriteEffectTool(tool)) { tier = 'definite'; return; }
            if (mayMutateTool(tool) && tier === 'none') tier = 'possible';
        });
        return tier;
    }

    // Convenience for consumers that only need the boolean.
    function turnHasFileMutations(turn) {
        return turnMutationTier(turn) !== 'none';
    }

    // Does adding/removing this node change a turn's answer? Used by the
    // hover-tray MutationObserver so a card appearing mid-stream re-classifies
    // the turn it landed in.
    function isMutationCardNode(node) {
        if (!node || node.nodeType !== 1) return false;
        return _hasClass(node, 'file-diff-card') || _hasClass(node, 'trc-card');
    }

    var api = {
        REVERTABLE_CARD_SELECTOR: REVERTABLE_CARD_SELECTOR,
        TOOL_CARD_SELECTOR: TOOL_CARD_SELECTOR,
        MUTATION_CARD_SELECTOR: MUTATION_CARD_SELECTOR,
        TOOL_NAME_ATTR: TOOL_NAME_ATTR,
        WRITE_EFFECT_TOOLS: WRITE_EFFECT_TOOLS,
        MAY_MUTATE_TOOLS: MAY_MUTATE_TOOLS,
        isWriteEffectTool: isWriteEffectTool,
        mayMutateTool: mayMutateTool,
        fileDiffCardsIn: fileDiffCardsIn,
        revertableCardsIn: revertableCardsIn,
        turnHasRevertableWork: turnHasRevertableWork,
        turnMutationTier: turnMutationTier,
        turnHasFileMutations: turnHasFileMutations,
        isMutationCardNode: isMutationCardNode,
    };

    if (typeof window !== 'undefined') window.TurnRevertScope = api;
})();
