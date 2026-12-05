// js/components/revert-preview-payloads.js
//
// Pure render builders for the RevertPreviewModal across two modes:
// (1) the legacy "variant" mode (Sprint 12 Wave 1B) -- card / fork /
// rewind / fork_and_rewind, with the loading / error / confirming state
// surfaces; and (2) the Sprint 12.6 Slice 5 "action" mode --
// Regenerate / OG Revert / Fork / Fork+Rewind, with a pre-load / ready /
// executing three-state machine and an atomic uninterruptible execute
// surface per spec section 12.9.
//
// Every export here is a pure DOM-construction function. None of these
// functions touch component instance state, register document-level
// listeners, or schedule timers. They take a payload (or message) and
// return a detached DOM subtree the caller appends into the modal body.
//
// ASCII purity: SVG glyphs, the diff-stat slash separator, and every
// label string are cp1252-safe. No emoji, no smart quotes.

'use strict';

// Number of message previews shown inline in the Variant 1 (fork) header
// before collapsing the remainder behind an "...and N more" overflow line.
// Spec section 4.2 caps `discarded_previews` at 5; we honor the same
// ceiling here so the inline list never grows unbounded even if the
// upstream payload changes.
const FORK_PREVIEW_LIMIT = 5;

// -----------------------------------------------------------------
// Variant 4 (card) -- single file row
// -----------------------------------------------------------------

function buildCardRow(payload) {
    const row = document.createElement('div');
    // Phase C BUG-1-prime: the `file-list-row` class hook is the
    // anchor the action-mode destructive scoping selectors in
    // revert-preview-modal.css ([data-destructive="true"] .file-list-row)
    // depend on for the rose tint to layer. Variant mode never sets
    // data-destructive on its root, so the hook is a no-op there;
    // action mode's destructive actions (OG Revert, Fork+Rewind) pick
    // up the rose treatment automatically once the root carries the
    // attribute.
    row.className = [
        'rpm-file-row',
        'file-list-row',
        'flex', 'items-center', 'gap-2',
        'px-3', 'py-2',
        'bg-[#0d0d0f]',
        'border', 'border-[#27272a]',
        'rounded-md',
    ].join(' ');
    // Sprint 12.5 Slice 2E -- spec Section 5.6 row testid for the
    // collated per-file display. One row per file regardless of how
    // many EditLog records the revert window holds for that path.
    row.setAttribute('data-testid', 'revert-file-row');

    // Document-icon glyph (left)
    const icon = document.createElement('i');
    icon.className = 'fa-solid fa-file-lines text-cyan-400 text-sm shrink-0';
    icon.setAttribute('aria-hidden', 'true');
    row.appendChild(icon);

    // Filename, middle-truncated via CSS direction trick; full path on title hover.
    const fullPath = typeof payload.path === 'string' ? payload.path : '(unknown file)';
    const nameWrap = document.createElement('span');
    nameWrap.className = 'rpm-file-name flex-1 min-w-0 text-xs text-gray-200 truncate';
    nameWrap.title = fullPath;
    nameWrap.textContent = middleTruncate(fullPath, 48);
    row.appendChild(nameWrap);

    // Action stat (right): Delete or Restore (with diff stats subtext).
    row.appendChild(buildActionStat(payload));

    return row;
}

// Spec Section 5.6 (Sprint 12.5 collation contract): every entry is
// `net_action: 'delete'` or `net_action: 'restore'`. The legacy `action`
// field with an `'edit'` value is RETIRED -- per-record enumeration was
// replaced by a per-file collated payload upstream in
// `_collate_records_to_file_actions`.
//
// Render rules:
//   net_action === 'delete'  -> "Delete" in red, no diff-stats subtext.
//   net_action === 'restore' -> "Restore" in green, with "+N / -M"
//                                subtext when diff_stats has non-zero
//                                additions or removals; subtext is
//                                suppressed when both counts are zero.
function buildActionStat(payload) {
    const stat = document.createElement('span');
    stat.className = 'rpm-stat text-[11px] font-mono shrink-0 inline-flex items-center gap-1.5';

    const netAction = payload && payload.net_action;

    if (netAction === 'delete') {
        stat.classList.add('text-red-400');
        stat.textContent = 'Delete';
        return stat;
    }

    // net_action === 'restore' (the only remaining case per spec 5.6).
    // We treat any non-'delete' value as a restore so a missing /
    // malformed payload still surfaces the safer "Restore" framing
    // rather than a silent no-op.
    stat.classList.add('text-emerald-400');

    const stats = payload && payload.diff_stats ? payload.diff_stats : { added: 0, removed: 0 };
    const added = Number.isFinite(stats.added) ? stats.added : 0;
    const removed = Number.isFinite(stats.removed) ? stats.removed : 0;

    // Suppress the diff-stat subtext when both counts are zero (no
    // visible churn to report). This keeps the row uncluttered on
    // pure-existence restores (e.g., recreating a file from
    // pre_content where the disk currently lacks it but content is
    // numerically identical to the baseline at this layer). In the
    // zero-diff branch we keep the label rendering as a leaf text
    // node so consumers (and the harness) can read the stat span's
    // textContent directly.
    if (added === 0 && removed === 0) {
        stat.textContent = 'Restore';
        return stat;
    }

    const label = document.createElement('span');
    label.className = 'rpm-stat-label';
    label.textContent = 'Restore';
    stat.appendChild(label);

    const addedSpan = document.createElement('span');
    addedSpan.className = 'text-emerald-400';
    addedSpan.textContent = `+${added}`;

    // Forward-slash separator (not whitespace) so the diff-stat is
    // legible to color-blind users in monochrome rendering. The slash
    // is ASCII-pure and survives the cp1252 terminal invariant.
    const sep = document.createElement('span');
    sep.className = 'rpm-stat-sep text-gray-500 mx-1';
    sep.textContent = '/';

    const removedSpan = document.createElement('span');
    removedSpan.className = 'text-red-400';
    removedSpan.textContent = `-${removed}`;

    stat.appendChild(addedSpan);
    stat.appendChild(sep);
    stat.appendChild(removedSpan);

    return stat;
}

// -----------------------------------------------------------------
// Non-revertable footer -- collapsed disclosure
// -----------------------------------------------------------------

function buildNonRevertableFooter(entries) {
    const footer = document.createElement('div');
    footer.className = 'rpm-non-revertable-footer mt-2 pt-2 border-t border-[#27272a]';
    footer.setAttribute('data-testid', 'revert-preview-non-revertable');

    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = [
        'rpm-non-revertable-toggle',
        'w-full',
        'flex', 'items-center', 'gap-2',
        'px-2', 'py-1.5',
        'text-[11px]', 'text-gray-400',
        'rounded-md',
        'transition-colors',
        'hover:bg-white/5', 'hover:text-gray-200',
        'focus:outline-none', 'focus:ring-2', 'focus:ring-cyan-500/40',
    ].join(' ');
    toggle.setAttribute('aria-expanded', 'false');
    toggle.setAttribute('data-testid', 'revert-preview-non-revertable-toggle');

    toggle.innerHTML =
        '<svg class="rpm-chevron shrink-0 w-3 h-3 transition-transform" ' +
        'viewBox="0 0 12 12" aria-hidden="true">' +
        '<path d="M4 2 L8 6 L4 10" fill="none" stroke="currentColor" ' +
        'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>' +
        '</svg>' +
        `<span class="rpm-non-revertable-label flex-1 text-left">+ ${entries.length} ` +
        `non-revertable side effect${entries.length === 1 ? '' : 's'} (bash commands)</span>`;
    footer.appendChild(toggle);

    const body = document.createElement('div');
    body.className = 'rpm-non-revertable-body';
    body.setAttribute('data-testid', 'revert-preview-non-revertable-body');

    const inner = document.createElement('div');
    inner.className = 'rpm-non-revertable-inner flex flex-col gap-1 px-2 py-2';
    entries.forEach((entry) => {
        inner.appendChild(buildNonRevertableRow(entry));
    });
    body.appendChild(inner);
    footer.appendChild(body);

    toggle.addEventListener('click', (e) => {
        e.stopPropagation();
        const expanded = footer.classList.contains('rpm-expanded');
        if (expanded) {
            footer.classList.remove('rpm-expanded');
            toggle.setAttribute('aria-expanded', 'false');
        } else {
            footer.classList.add('rpm-expanded');
            toggle.setAttribute('aria-expanded', 'true');
        }
    });

    return footer;
}

function buildNonRevertableRow(entry) {
    const row = document.createElement('div');
    row.className = [
        'rpm-non-revertable-row',
        'flex', 'items-start', 'gap-2',
        'px-2', 'py-1',
        'bg-[#0d0d0f]',
        'border', 'border-[#27272a]',
        'rounded',
    ].join(' ');

    const tool = (entry && entry.tool) || 'bash';
    const toolBadge = document.createElement('span');
    toolBadge.className = 'rpm-non-revertable-tool shrink-0 text-[10px] font-mono text-amber-300 px-1';
    toolBadge.textContent = `$${tool === 'bash' ? '' : `[${tool}]`}`;
    row.appendChild(toolBadge);

    const cmdRaw = typeof entry.command === 'string' ? entry.command : '';
    const cmdTrimmed = cmdRaw.length > 60 ? cmdRaw.slice(0, 57) + '...' : cmdRaw;
    const cmd = document.createElement('span');
    cmd.className = 'rpm-non-revertable-cmd flex-1 min-w-0 text-[11px] font-mono text-gray-300 truncate';
    cmd.textContent = cmdTrimmed;
    cmd.title = cmdRaw;
    row.appendChild(cmd);

    if (Number.isFinite(entry.at_index)) {
        const idx = document.createElement('span');
        idx.className = 'rpm-non-revertable-idx shrink-0 text-[10px] font-mono text-gray-500';
        idx.textContent = `@${entry.at_index}`;
        row.appendChild(idx);
    }

    return row;
}

// -----------------------------------------------------------------
// Already-reverted footer (Variants 2, 3) -- spec section 7.11
// -----------------------------------------------------------------

// Payload entry shape:
//   { path: string, timestamp: string (ISO-8601), operation: "revert" | "rewind" }
//
// Read from the discarded `ide_event` rows in the truncation range. The
// footer is informational -- the listed file changes are NOT in the
// `affected_files` list because EditLog already popped them; the footer
// surfaces them so a user reading both the modal payload and the chat
// (where stale tool cards may still be visible above the modal) is not
// confused about why those files are absent from the rollback list.
function buildAlreadyRevertedFooter(entries) {
    const footer = document.createElement('div');
    footer.className = 'rpm-already-reverted-footer mt-2 pt-2 border-t border-[#27272a]';
    footer.setAttribute('data-testid', 'revert-preview-already-reverted');

    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = [
        'rpm-already-reverted-toggle',
        'w-full',
        'flex', 'items-center', 'gap-2',
        'px-2', 'py-1.5',
        'text-[11px]', 'text-gray-400',
        'rounded-md',
        'transition-colors',
        'hover:bg-white/5', 'hover:text-gray-200',
        'focus:outline-none', 'focus:ring-2', 'focus:ring-cyan-500/40',
    ].join(' ');
    toggle.setAttribute('aria-expanded', 'false');
    toggle.setAttribute('data-testid', 'revert-preview-already-reverted-toggle');

    toggle.innerHTML =
        '<svg class="rpm-chevron shrink-0 w-3 h-3 transition-transform" ' +
        'viewBox="0 0 12 12" aria-hidden="true">' +
        '<path d="M4 2 L8 6 L4 10" fill="none" stroke="currentColor" ' +
        'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>' +
        '</svg>' +
        `<span class="rpm-already-reverted-label flex-1 text-left">Note: ${entries.length} ` +
        `file change${entries.length === 1 ? '' : 's'} in this range ` +
        `${entries.length === 1 ? 'was' : 'were'} already reverted earlier ` +
        `and will not be rolled back again.</span>`;
    footer.appendChild(toggle);

    const body = document.createElement('div');
    body.className = 'rpm-already-reverted-body';
    body.setAttribute('data-testid', 'revert-preview-already-reverted-body');

    const inner = document.createElement('div');
    inner.className = 'rpm-already-reverted-inner flex flex-col gap-1 px-2 py-2';
    entries.forEach((entry) => {
        inner.appendChild(buildAlreadyRevertedRow(entry));
    });
    body.appendChild(inner);
    footer.appendChild(body);

    toggle.addEventListener('click', (e) => {
        e.stopPropagation();
        const expanded = footer.classList.contains('rpm-expanded');
        if (expanded) {
            footer.classList.remove('rpm-expanded');
            toggle.setAttribute('aria-expanded', 'false');
        } else {
            footer.classList.add('rpm-expanded');
            toggle.setAttribute('aria-expanded', 'true');
        }
    });

    return footer;
}

function buildAlreadyRevertedRow(entry) {
    const row = document.createElement('div');
    row.className = [
        'rpm-already-reverted-row',
        'flex', 'items-start', 'gap-2',
        'px-2', 'py-1',
        'bg-[#0d0d0f]',
        'border', 'border-[#27272a]',
        'rounded',
    ].join(' ');

    const op = (entry && entry.operation) || 'revert';
    const opBadge = document.createElement('span');
    opBadge.className = 'rpm-already-reverted-op shrink-0 text-[10px] font-mono text-gray-400 px-1';
    opBadge.textContent = op;
    row.appendChild(opBadge);

    const pathRaw = typeof entry.path === 'string' ? entry.path : '(unknown file)';
    const pathSpan = document.createElement('span');
    pathSpan.className = 'rpm-already-reverted-path flex-1 min-w-0 text-[11px] font-mono text-gray-300 truncate';
    pathSpan.textContent = middleTruncate(pathRaw, 48);
    pathSpan.title = pathRaw;
    row.appendChild(pathSpan);

    const tsRaw = typeof entry.timestamp === 'string' ? entry.timestamp : '';
    if (tsRaw) {
        const ts = document.createElement('span');
        ts.className = 'rpm-already-reverted-ts shrink-0 text-[10px] font-mono text-gray-500';
        ts.textContent = tsRaw;
        row.appendChild(ts);
    }

    return row;
}

// -----------------------------------------------------------------
// Error state (spec section 4.4)
// -----------------------------------------------------------------

// Error block: amber circular alert glyph + role="alert" message. The
// Retry button is returned separately by buildRetryButton so the parent
// can wire its click handler in the footer slot.
function buildErrorState(message) {
    const wrap = document.createElement('div');
    wrap.className = 'rpm-error flex flex-col items-center gap-3 py-6 px-4';
    wrap.setAttribute('data-testid', 'revert-preview-error');

    const iconWrap = document.createElement('span');
    iconWrap.className = 'rpm-error-icon text-amber-400';
    iconWrap.setAttribute('aria-hidden', 'true');
    iconWrap.innerHTML =
        '<svg class="w-6 h-6" viewBox="0 0 24 24" fill="none">' +
        '<circle cx="12" cy="12" r="10" stroke="currentColor" stroke-width="1.5"/>' +
        '<path d="M12 7v6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>' +
        '<circle cx="12" cy="16.5" r="1" fill="currentColor"/>' +
        '</svg>';
    wrap.appendChild(iconWrap);

    const text = document.createElement('p');
    text.className = 'rpm-error-message text-center text-xs text-gray-200 leading-relaxed';
    text.setAttribute('role', 'alert');
    text.textContent = typeof message === 'string' && message.length > 0
        ? message
        : 'Something went wrong while preparing the preview.';
    wrap.appendChild(text);

    return wrap;
}

// Ghost Cancel button. The parent wires the click handler.
function buildCancelButton() {
    const cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = [
        'rpm-btn-ghost',
        'px-3', 'py-1.5',
        'text-xs', 'font-medium',
        'text-gray-300',
        'rounded-md',
        'transition-colors', 'transition-transform',
        'hover:bg-white/5', 'hover:text-gray-100',
        'focus:outline-none', 'focus:ring-2', 'focus:ring-cyan-500/40',
    ].join(' ');
    cancelBtn.textContent = 'Cancel';
    cancelBtn.setAttribute('data-testid', 'revert-preview-cancel');
    return cancelBtn;
}

// Focusable Retry button for the error-state footer.
function buildRetryButton() {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = [
        'rpm-btn-primary',
        'inline-flex', 'items-center', 'gap-1.5',
        'px-3', 'py-1.5',
        'text-xs', 'font-semibold',
        'text-white',
        'bg-amber-600',
        'rounded-md',
        'shadow', 'shadow-amber-900/40',
        'transition-colors', 'transition-transform',
        'hover:bg-amber-500',
        'focus:outline-none', 'focus:ring-2', 'focus:ring-amber-300/60',
    ].join(' ');
    btn.innerHTML =
        '<i class="fa-solid fa-rotate text-[11px]" aria-hidden="true"></i>' +
        '<span>Retry</span>';
    btn.setAttribute('data-testid', 'revert-preview-retry');
    return btn;
}

// -----------------------------------------------------------------
// Action mode (Sprint 12.6 Slice 5) -- per-action config + builders
// -----------------------------------------------------------------
//
// Reusable confirmation surface for the four Sprint 12.6 actions. Each
// config: title (spec section 2 verbatim), actionDeclaration (one-sentence
// summary), sections list ('fileList' | 'anchorText' | 'cannotUndo'),
// primaryLabel, executingLabel (spec section 12.9 atomic execute),
// primaryGlyph, destructive flag (rose palette), testidDiscriminator.
// File-list rendering is owned by Slice 6; this module emits only a slot.

const ACTION_CONFIGS = {
    'Regenerate': {
        title: 'Confirm regenerate',
        actionDeclaration: 'Discard the current response and generate a new one. File edits from this response will be rolled back.',
        sections: ['fileList', 'cannotUndo'],
        primaryLabel: 'Regenerate',
        executingLabel: 'Regenerating...',
        primaryGlyph: 'fa-rotate-left',
        destructive: false,
        testidDiscriminator: 'revert-preview-action-regenerate',
    },
    'OG Revert': {
        title: 'Confirm rewind',
        // OG Revert reverts BOTH chat (in-place truncation) + files (LA-ratified
        // 2026-06-20, ADR-048); fork-and-rewind is the fork-backed preserve path.
        // The copy must NOT claim "chat preserved" -- it truncates irrecoverably.
        actionDeclaration: 'The assistant will roll back to the previous checkpoint. Messages from this point forward are removed, and ',
        actionDeclWarn: 'file contents at the prior revision will be restored',
        actionDeclSuffix: ' in place. To keep this chat, use Fork and rewind instead.',
        sections: ['fileList', 'anchorText', 'cannotUndo'],
        primaryLabel: 'Revert',
        executingLabel: 'Reverting...',
        primaryGlyph: 'fa-rotate-left',
        destructive: true,
        testidDiscriminator: 'revert-preview-action-og-revert',
    },
    // 2026-07-26 -- the per-turn file revert reached from the kebab's "Revert
    // this change". Scope is deliberately narrower than OG Revert: files only,
    // chat history untouched. The declaration says so explicitly because the
    // two items sit next to each other in the same menu and the difference
    // between them is the whole reason both exist.
    'Revert Turn': {
        title: 'Revert this change',
        actionDeclaration: 'Roll back the file edits made by this response. The conversation is left as it is, and ',
        actionDeclWarn: 'the files below are restored to their state before this response',
        actionDeclSuffix: '.',
        sections: ['fileList', 'cannotUndo'],
        primaryLabel: 'Revert files',
        executingLabel: 'Reverting...',
        primaryGlyph: 'fa-rotate-left',
        destructive: true,
        testidDiscriminator: 'revert-preview-action-revert-turn',
    },
    'Fork': {
        title: 'Confirm fork',
        actionDeclaration: 'Create a new conversation branch from this point. The original chat is preserved.',
        sections: ['anchorText'],
        primaryLabel: 'Fork',
        executingLabel: 'Forking...',
        primaryGlyph: 'fa-code-fork',
        destructive: false,
        testidDiscriminator: 'revert-preview-action-fork',
    },
    'Fork+Rewind': {
        title: 'Confirm fork & rewind',
        actionDeclaration: 'Create a new branch and roll back files. The original chat is preserved with a warning marker.',
        sections: ['fileList', 'anchorText', 'cannotUndo'],
        primaryLabel: 'Fork & Rewind',
        executingLabel: 'Forking and reverting...',
        primaryGlyph: 'fa-code-fork',
        destructive: true,
        testidDiscriminator: 'revert-preview-action-fork-rewind',
    },
};

// Sections render in the order declared by the config so visual stacking
// stays deterministic across actions. The fileList section emits a slot
// host AND, when payload.affected_files is a non-empty array, populates
// the slot with collated card rows inline so action-mode achieves the
// same visual card-shell parity as variant mode's rewind / fork+rewind
// payloads (Phase C BUG-1-prime). The slot remains the integration point
// for setFileListContent / setFileListNode -- the parent's
// _applyFileListSlot overrides the default inline content when an
// external file-list component (Slice 6 territory) injects its own DOM.
function buildActionPayload(config, payload) {
    const wrap = document.createElement('div');
    wrap.className = 'rpm-action-payload flex flex-col gap-3';
    wrap.setAttribute('data-testid', 'revert-preview-action-payload');

    // Action declaration line -- always rendered, regardless of sections.
    wrap.appendChild(
        (payload && typeof payload.actionDeclaration === 'string' && payload.actionDeclaration)
            ? buildActionDeclaration(payload.actionDeclaration)
            : buildActionDeclaration(config)
    );

    const sections = Array.isArray(config.sections) ? config.sections : [];
    const anchorText = (payload && typeof payload.anchorText === 'string') ? payload.anchorText : '';
    const cannotUndoText = (payload && typeof payload.cannotUndoText === 'string') ? payload.cannotUndoText : '';
    const affectedFiles = (payload && Array.isArray(payload.affected_files)) ? payload.affected_files : [];

    for (const section of sections) {
        if (section === 'fileList') {
            wrap.appendChild(buildFileListSlot(affectedFiles));
        } else if (section === 'anchorText') {
            wrap.appendChild(buildAnchorTextPreview(anchorText));
        } else if (section === 'cannotUndo') {
            wrap.appendChild(buildCannotUndoWarning(cannotUndoText));
        }
    }

    return wrap;
}

function buildActionDeclaration(configOrText) {
    const block = document.createElement('p');
    block.className = 'modal-decl';
    block.setAttribute('data-testid', 'revert-preview-action-declaration');

    if (typeof configOrText === 'string') {
        block.textContent = configOrText;
        return block;
    }

    const config = configOrText;
    if (config.actionDeclWarn) {
        block.appendChild(document.createTextNode(config.actionDeclaration));
        const warn = document.createElement('span');
        warn.className = 'warn';
        warn.textContent = config.actionDeclWarn;
        block.appendChild(warn);
        if (config.actionDeclSuffix) {
            block.appendChild(document.createTextNode(config.actionDeclSuffix));
        }
    } else {
        block.textContent = typeof config.actionDeclaration === 'string'
            ? config.actionDeclaration : '';
    }

    return block;
}

// DESIGN-SPEC §13 file list row. Renders a single affected-file entry
// with filename left-aligned and colored diff stats right-aligned in
// monospace. "regenerated" label for full-file restorations (the
// original action deleted the file; the revert brings it back).
function buildFileListRow(payload) {
    const row = document.createElement('div');
    row.className = 'modal-file-row file-list-row';
    row.setAttribute('role', 'listitem');
    row.setAttribute('data-testid', 'revert-file-row');

    const fullPath = typeof payload.path === 'string' ? payload.path : '(unknown file)';
    const name = document.createElement('span');
    name.className = 'modal-file-name';
    name.title = fullPath;
    name.textContent = fullPath;
    row.appendChild(name);

    const statsWrap = document.createElement('span');
    statsWrap.className = 'modal-file-stats';

    const stats = payload && payload.diff_stats ? payload.diff_stats : { added: 0, removed: 0 };
    const added = Number.isFinite(stats.added) ? stats.added : 0;
    const removed = Number.isFinite(stats.removed) ? stats.removed : 0;
    const netAction = payload && payload.net_action;

    if (netAction === 'delete') {
        if (removed > 0) {
            const del = document.createElement('span');
            del.className = 'stat-del';
            del.textContent = '-' + removed;
            statsWrap.appendChild(del);
        }
    } else if (removed === 0 && added > 0) {
        const label = document.createElement('span');
        label.className = 'stat-label';
        label.textContent = 'regenerated';
        statsWrap.appendChild(label);
        const addSpan = document.createElement('span');
        addSpan.className = 'stat-add';
        addSpan.textContent = '+' + added;
        statsWrap.appendChild(addSpan);
    } else {
        if (removed > 0) {
            const del = document.createElement('span');
            del.className = 'stat-del';
            del.textContent = '-' + removed;
            statsWrap.appendChild(del);
        }
        if (removed > 0 && added > 0) {
            const sep = document.createElement('span');
            sep.className = 'stat-sep';
            sep.textContent = ' / ';
            statsWrap.appendChild(sep);
        }
        if (added > 0) {
            const addSpan = document.createElement('span');
            addSpan.className = 'stat-add';
            addSpan.textContent = '+' + added;
            statsWrap.appendChild(addSpan);
        }
    }

    row.appendChild(statsWrap);
    return row;
}

// Mount slot for the action-mode file list. Renders the DESIGN-SPEC §13
// grid layout with 1px gap separators. The parent's setFileListContent /
// setFileListNode API can still override by clearing the slot and
// injecting custom DOM. An empty affectedFiles list leaves the slot
// childless; the `.rpm-file-list-slot:empty` CSS rule hides the slot.
function buildFileListSlot(affectedFiles) {
    const slot = document.createElement('div');
    slot.className = 'rpm-file-list-slot';
    slot.setAttribute('data-testid', 'revert-preview-file-list-slot');

    const files = Array.isArray(affectedFiles) ? affectedFiles : [];
    if (files.length > 0) {
        const container = document.createElement('div');
        container.className = 'modal-file-list';
        container.setAttribute('role', 'list');
        container.setAttribute('aria-label', 'Files affected');
        container.setAttribute('data-testid', 'revert-preview-file-list-container');
        files.forEach((file) => {
            container.appendChild(buildFileListRow(file || {}));
            // When the file is roles.json the backend attaches one entry
            // per role that will be affected. Render those as indented
            // sub-rows beneath the file row so the user sees role names
            // and per-role actions instead of just "roles.json -10".
            const roleChanges = file && Array.isArray(file.role_changes) ? file.role_changes : [];
            roleChanges.forEach((rc) => {
                container.appendChild(buildRoleChangeRow(rc || {}));
            });
        });
        slot.appendChild(container);
    }

    return slot;
}

// One row per role inside the roles.json file row. The display reads
// "ROLE: <name>" on the left and a colored action chip on the right
// (DELETE in red for revert-removes-a-create, RESTORE in green for
// revert-restores-a-delete, MODIFY in amber for revert-rolls-back-edit).
function buildRoleChangeRow(roleChange) {
    const row = document.createElement('div');
    row.className = 'modal-file-row file-list-row modal-role-change-row';
    row.setAttribute('role', 'listitem');
    row.setAttribute('data-testid', 'revert-role-change-row');
    row.style.cssText = 'padding-left:24px;font-size:11px;';

    const label = document.createElement('span');
    label.className = 'modal-file-name';
    const displayName = (typeof roleChange.name === 'string' && roleChange.name)
        ? roleChange.name
        : (typeof roleChange.role_id === 'string' ? roleChange.role_id : '(unknown role)');
    label.textContent = 'ROLE: ' + displayName;
    label.title = (typeof roleChange.role_id === 'string') ? roleChange.role_id : '';
    row.appendChild(label);

    const action = (typeof roleChange.action === 'string') ? roleChange.action : '';
    const chip = document.createElement('span');
    chip.className = 'modal-file-stats';
    if (action === 'delete') {
        chip.innerHTML = '<span class="stat-del" style="font-weight:600">DELETE</span>';
    } else if (action === 'restore') {
        chip.innerHTML = '<span class="stat-add" style="font-weight:600">RESTORE</span>';
    } else if (action === 'modify') {
        chip.innerHTML = '<span style="color:#fbbf24;font-weight:600">MODIFY</span>';
    } else {
        chip.textContent = action.toUpperCase();
    }
    row.appendChild(chip);
    return row;
}

// Anchor text preview -- shows the message text that will pre-populate
// the destination prompt input. Empty payload renders a placeholder so
// the section presence stays visually stable pre-wire.
function buildAnchorTextPreview(text) {
    const wrap = document.createElement('div');
    wrap.className = 'rpm-anchor-preview flex flex-col gap-1';
    wrap.setAttribute('data-testid', 'revert-preview-anchor-preview');

    const label = document.createElement('div');
    label.className = 'rpm-anchor-preview-label text-[11px] font-medium text-gray-400 uppercase tracking-wide';
    label.textContent = 'Anchor text moves to prompt input';
    wrap.appendChild(label);

    const body = document.createElement('p');
    body.className = 'rpm-anchor-preview-body text-xs text-gray-300 leading-relaxed bg-[#0d0d0f] border border-[#27272a] rounded-md px-2 py-1.5';
    const raw = typeof text === 'string' ? text : '';
    body.textContent = raw.length > 0
        ? (raw.length > 240 ? raw.slice(0, 237) + '...' : raw)
        : '(anchor text unavailable)';
    if (raw.length > 0) body.title = raw;
    wrap.appendChild(body);

    return wrap;
}

// Cannot-be-undone warning. Used by destructive actions and also by
// Regenerate (whose file revert side is irreversible per spec section 2).
function buildCannotUndoWarning(text) {
    const wrap = document.createElement('p');
    wrap.className = 'rpm-cannot-undo flex items-start gap-2 text-xs text-amber-300 leading-relaxed';
    wrap.setAttribute('data-testid', 'revert-preview-cannot-undo');
    wrap.setAttribute('role', 'note');

    const icon = document.createElement('span');
    icon.className = 'rpm-cannot-undo-icon shrink-0 mt-0.5';
    icon.setAttribute('aria-hidden', 'true');
    icon.innerHTML =
        '<svg class="w-3.5 h-3.5" viewBox="0 0 16 16" fill="none">' +
        '<path d="M8 1.5 L15 14 L1 14 Z" fill="none" stroke="currentColor" ' +
        'stroke-width="1.4" stroke-linejoin="round"/>' +
        '<path d="M8 6 L8 10" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>' +
        '<circle cx="8" cy="12" r="0.8" fill="currentColor"/>' +
        '</svg>';
    wrap.appendChild(icon);

    const label = document.createElement('span');
    label.className = 'rpm-cannot-undo-label flex-1';
    label.textContent = (typeof text === 'string' && text.length > 0)
        ? text
        : 'This action cannot be undone.';
    wrap.appendChild(label);

    return wrap;
}

// Primary action button. Stamps a destructive-palette class hook when
// the action config marks the primary action destructive.
function buildActionPrimaryButton(config) {
    const btn = document.createElement('button');
    btn.type = 'button';
    const palette = config.destructive
        ? ['bg-rose-600', 'shadow', 'shadow-rose-900/40', 'hover:bg-rose-500', 'focus:ring-rose-300/60', 'rpm-btn-primary-destructive']
        : ['bg-cyan-600', 'shadow', 'shadow-cyan-900/40', 'hover:bg-cyan-500', 'focus:ring-cyan-300/60'];
    btn.className = [
        'rpm-btn-primary',
        'inline-flex', 'items-center', 'gap-1.5',
        'px-3', 'py-1.5',
        'text-xs', 'font-semibold',
        'text-white', 'rounded-md',
        'transition-colors', 'transition-transform',
        'focus:outline-none', 'focus:ring-2',
        ...palette,
    ].join(' ');
    btn.innerHTML =
        `<i class="fa-solid ${escapeAttr(config.primaryGlyph)} text-[11px]" aria-hidden="true"></i>` +
        `<span>${escapeText(config.primaryLabel)}</span>`;
    btn.setAttribute('data-testid', 'revert-preview-confirm');
    return btn;
}

// Pre-load primary button -- visually identical to the ready-state
// primary button but disabled (aria-disabled + the disabled class hook)
// per spec section 12.9 pre-load contract.
function buildActionPreloadButton(config) {
    const btn = buildActionPrimaryButton(config);
    btn.setAttribute('aria-disabled', 'true');
    btn.setAttribute('disabled', 'disabled');
    btn.classList.add('rpm-btn-primary-disabled');
    return btn;
}

// Executing-state surface (spec section 12.9 atomic uninterruptible).
// Replaces the entire footer row -- no Cancel, no Confirm. Action-mode
// analog of buildConfirmingState with config-driven in-progress label.
function buildExecutingState(executingLabel) {
    const wrap = document.createElement('div');
    wrap.className = 'rpm-executing inline-flex items-center gap-2 text-xs text-gray-200';
    wrap.setAttribute('data-testid', 'revert-preview-executing');
    wrap.setAttribute('role', 'status');

    const spinner = document.createElement('span');
    spinner.className = 'rpm-spinner';
    spinner.setAttribute('aria-hidden', 'true');
    spinner.innerHTML =
        '<svg class="w-4 h-4" viewBox="0 0 24 24" fill="none">' +
        '<circle cx="12" cy="12" r="9" stroke="currentColor" stroke-width="2" ' +
        'stroke-dasharray="40 60" stroke-linecap="round"/>' +
        '</svg>';
    wrap.appendChild(spinner);

    const text = document.createElement('span');
    text.className = 'rpm-executing-label';
    text.textContent = typeof executingLabel === 'string' && executingLabel.length > 0
        ? executingLabel
        : 'Working...';
    wrap.appendChild(text);

    return wrap;
}

// -----------------------------------------------------------------
// Helpers (shared)
// -----------------------------------------------------------------

function middleTruncate(text, max) {
    if (typeof text !== 'string') return '';
    if (text.length <= max) return text;
    const ellipsis = '...';
    const keep = max - ellipsis.length;
    const head = Math.ceil(keep / 2);
    const tail = Math.floor(keep / 2);
    return text.slice(0, head) + ellipsis + text.slice(text.length - tail);
}

function escapeText(s) {
    if (s == null) return '';
    return String(s)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');
}

function escapeAttr(s) {
    if (s == null) return '';
    return String(s).replace(/[^a-zA-Z0-9_-]/g, '');
}

// -----------------------------------------------------------------
// Exports
// -----------------------------------------------------------------

export {
    ACTION_CONFIGS,
    buildCardRow,
    buildActionStat,
    buildFileListRow,
    buildNonRevertableFooter,
    buildNonRevertableRow,
    buildAlreadyRevertedFooter,
    buildAlreadyRevertedRow,
    buildErrorState,
    buildCancelButton,
    buildRetryButton,
    buildActionPayload,
    buildActionDeclaration,
    buildFileListSlot,
    buildAnchorTextPreview,
    buildCannotUndoWarning,
    buildActionPrimaryButton,
    buildActionPreloadButton,
    buildExecutingState,
    middleTruncate,
    escapeText,
    escapeAttr,
};

// Expose on window for the eval-based test harness pattern. The
// test_revert_preview_modal.js harness reads source files, strips ES
// export keywords, evals into the test scope, and reaches the symbols
// via the global hooks set up here.
if (typeof window !== 'undefined') {
    window.__revertPreviewPayloads = {
        ACTION_CONFIGS,
        buildCardRow,
        buildActionStat,
        buildFileListRow,
        buildNonRevertableFooter,
        buildNonRevertableRow,
        buildAlreadyRevertedFooter,
        buildAlreadyRevertedRow,
        buildErrorState,
        buildCancelButton,
        buildRetryButton,
        buildActionPayload,
        buildActionDeclaration,
        buildFileListSlot,
        buildAnchorTextPreview,
        buildCannotUndoWarning,
        buildActionPrimaryButton,
        buildActionPreloadButton,
        buildExecutingState,
        middleTruncate,
        escapeText,
        escapeAttr,
    };
}
