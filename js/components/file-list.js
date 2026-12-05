// js/components/file-list.js
//
// Hybrid scrollable + expandable file-list component for the
// Revert Parity Redux modal (Sprint 12.6 Slice 6).
//
// Consumes an array of FileRevertRecord-shaped objects (see
// server/engine_rebuild/revert_engine_redux.py) and produces a
// detached DOM subtree the caller appends into the modal body.
//
// Default geometry: a fixed-height container with internal
// vertical scrolling. An Expand / Collapse toggle below the
// container removes / restores the height cap on demand. The
// toggle state is per-mount; reopening the modal returns to
// the default collapsed pose.
//
// Pure render module. No global listeners attached at module
// load; the caller invokes attach() to wire the expand-toggle
// click handler after mounting the root into the document.
//
// ASCII purity: cp1252-safe. No emoji, no smart quotes.

'use strict';

// ----------------------------------------------------------------------
// Module configuration
// ----------------------------------------------------------------------

// Mirrors the spec Section 9.1 default of approximately ten rows of
// visible vertical space. The exact pixel value lives in the CSS
// (.file-list-container max-height); the JS-side constant is exposed
// only so options.maxRows can apply a per-mount override via inline
// style without forking the stylesheet.
const FILE_LIST_DEFAULT_MAX_ROWS = 10;

// Path-truncation budget for the row's path cell. Long paths render
// via the mid-path ellipsis helper below; this is the visible
// character count target before truncation kicks in. Tuned to match
// the default modal width's row capacity.
const FILE_LIST_PATH_MAX_CHARS = 56;

// Records with status in this set carry an active revert action.
// The aggregate footer counts records matching BOTH this set and
// the FILE_LIST_REVERT_ACTIONS set as the will-revert numerator.
const FILE_LIST_REVERT_STATUSES = ['revertable', 'recreatable', 'binary'];

// Records with action in this set will mutate filesystem state on
// confirm. The 'skip' action (used by failure rows + no_op records)
// is excluded.
const FILE_LIST_REVERT_ACTIONS = ['restore', 'delete', 'recreate'];

// ----------------------------------------------------------------------
// Record classification helpers
// ----------------------------------------------------------------------

// Records with status='no_op' represent files whose current disk
// content already matches the backup -- nothing to revert. Spec
// Section 8.5 + Domain 5.1 filter these from the rendered list
// entirely, so they neither show as rows nor count toward M.
function isRecordInScope(record) {
    if (!record || typeof record !== 'object') return false;
    return record.status !== 'no_op';
}

// True for records that will produce an observable state change on
// confirm. Drives the aggregate footer's N count.
function isWillRevertRecord(record) {
    if (!isRecordInScope(record)) return false;
    // S6c: a drift-protected / binary file is KEPT, not reverted -- it must
    // never count toward the will-revert numerator even though its status +
    // action otherwise look revertable. The backend sets will_skip via the
    // advisory drift_skip_annotation helper; the renderer trusts that flag.
    if (record.will_skip) return false;
    if (FILE_LIST_REVERT_STATUSES.indexOf(record.status) === -1) return false;
    if (FILE_LIST_REVERT_ACTIONS.indexOf(record.action) === -1) return false;
    return true;
}

// True for records the revert deliberately KEEPS (drift-protected or binary).
// Drives the aggregate footer's keep (M) count and the protected row chip.
// In-scope guard mirrors isWillRevertRecord so a filtered-out no_op record
// can never inflate the keep count.
function isWillSkipRecord(record) {
    if (!isRecordInScope(record)) return false;
    return !!record.will_skip;
}

// ----------------------------------------------------------------------
// Label derivation
// ----------------------------------------------------------------------

// Priority order matches the orchestrator MD's Spec Contract Section 3.1:
// the backend-supplied `label` field wins outright when present (it is
// the single source of truth for non-text statuses); when absent we
// derive from status + action + diff_stats.
function deriveRowLabel(record) {
    if (record && typeof record.label === 'string' && record.label.length > 0) {
        return record.label;
    }
    if (!record) return '[unknown]';

    switch (record.status) {
        case 'missing_backup':
            return '[cannot revert: backup missing]';
        case 'permission_denied':
            return '[cannot revert: permission denied]';
        case 'binary':
            return '[binary file]';
        case 'recreatable':
            return '[will be recreated from backup]';
        case 'revertable':
            if (record.action === 'delete') return '[created]';
            if (record.action === 'recreate') return '[will be recreated from backup]';
            if (record.diff_stats && typeof record.diff_stats === 'object') {
                const added = Number.isFinite(record.diff_stats.added)
                    ? record.diff_stats.added : 0;
                const removed = Number.isFinite(record.diff_stats.removed)
                    ? record.diff_stats.removed : 0;
                return formatDiffStats(added, removed);
            }
            return formatDiffStats(0, 0);
        default:
            return '[unknown]';
    }
}

// True when the derived row label represents a failure rather than a
// pending revert action. Failure rows get aria-describedby + a
// destructive text tone so screen readers announce the reason and
// sighted users see the row is non-revertable at a glance.
function isFailureLabel(record) {
    if (!record) return false;
    return record.status === 'missing_backup'
        || record.status === 'permission_denied';
}

function formatDiffStats(added, removed) {
    return '+' + String(added) + ' -' + String(removed);
}

// ----------------------------------------------------------------------
// Mid-path ellipsis
//
// Tracks the algorithm in revert-preview-payloads.js (middleTruncate at
// line ~692). Duplicated here so file-list.js can be loaded standalone
// without taking a module-graph dependency on the payloads bundle --
// callers in Phase C wiring slices instantiate the file-list before
// the payload builders are guaranteed to be on the page.
// ----------------------------------------------------------------------

function midPathTruncate(text, max) {
    if (typeof text !== 'string') return '';
    if (typeof max !== 'number' || max < 4) return text;
    if (text.length <= max) return text;
    const ellipsis = '...';
    const keep = max - ellipsis.length;
    const head = Math.ceil(keep / 2);
    const tail = Math.floor(keep / 2);
    return text.slice(0, head) + ellipsis + text.slice(text.length - tail);
}

// ----------------------------------------------------------------------
// Aggregate footer text
// ----------------------------------------------------------------------

// Returns the textContent for the aggregate footer given the records
// array. Caller decides whether to render the footer at all; this
// helper just computes the string. Edge cases per the orchestrator
// MD's Spec Contract Section 9.3:
//   - all in-scope records revertable (N === M, M >= 1): "Will revert
//     all M file(s)." with singular form when M === 1.
//   - no in-scope record revertable (N === 0, M >= 1): "No files can
//     be reverted."
//   - partial (0 < N < M): "Will revert N of M files."
//   - empty list (M === 0): caller hides the section; returning ''
//     here is a safety net rather than a rendering target.
function computeFooterText(records) {
    if (!Array.isArray(records)) return '';
    const inScope = records.filter(isRecordInScope);
    const M = inScope.length;
    if (M === 0) return '';
    const N = inScope.filter(isWillRevertRecord).length;
    // S6c: when the engine protects one or more drifted/binary files, the
    // footer mirrors the per-row "Keep" treatment with a symmetric summary so
    // the protection is can't-miss even if a Keep row is scrolled past in a
    // long list (spec Section 5). N = will-revert; keep = will-skip. Failures
    // remain visible per-row with their own labels and are not folded in here.
    const keep = inScope.filter(isWillSkipRecord).length;
    if (keep > 0) {
        return 'Will revert ' + N + ', keep ' + keep;
    }
    if (N === 0) return 'Cannot revert any files.';
    if (N === M) {
        if (M === 1) return 'Will revert all 1 file.';
        return 'Will revert all ' + M + ' files.';
    }
    return 'Will revert ' + N + ' of ' + M + ' files.';
}

// ----------------------------------------------------------------------
// Row rendering (DESIGN-SPEC Section 13 grid layout)
// ----------------------------------------------------------------------

function buildRowStats(record) {
    const wrap = document.createElement('span');
    wrap.className = 'modal-file-stats';

    // S6c -- PROTECTED row. A drift-protected (user-edited-since) or binary
    // file is KEPT, not reverted. This is a non-destructive safeguard, so the
    // chip is deliberately distinct from BOTH a normal revert stat AND the
    // destructive failure label (file-list-stat-failure): a calm indigo
    // "Keep" chip (see .file-list-stat-keep in file-list.css), never the
    // destructive red/italic failure tone. This branch precedes every other
    // branch so a Keep flag always wins. Wording is fixed by spec Section 5:
    // the reason explains WHY the file is preserved (protection, not failure),
    // and a binary is framed as a TYPE limit -- not an "unreadable"/"failed"
    // error. skip_reason 'binary' gets the binary copy; everything else
    // (including 'user_edited' and a defensive null) gets the drift copy.
    if (record && record.will_skip) {
        const chip = document.createElement('span');
        chip.className = 'stat-label file-list-stat-keep';
        chip.textContent = (record.skip_reason === 'binary')
            ? "Keep -- binary file (can't text-revert)"
            : 'Keep -- you edited this since';
        wrap.appendChild(chip);
        return wrap;
    }

    if (isFailureLabel(record)) {
        const label = document.createElement('span');
        label.className = 'stat-label file-list-stat-failure';
        label.textContent = deriveRowLabel(record);
        wrap.appendChild(label);
        return wrap;
    }

    if (record && record.status === 'binary') {
        const label = document.createElement('span');
        label.className = 'stat-label';
        label.textContent = 'binary';
        wrap.appendChild(label);
        return wrap;
    }

    const stats = record && record.diff_stats ? record.diff_stats : { added: 0, removed: 0 };
    const added = Number.isFinite(stats.added) ? stats.added : 0;
    const removed = Number.isFinite(stats.removed) ? stats.removed : 0;

    if (record && (record.action === 'recreate' || record.status === 'recreatable')) {
        const label = document.createElement('span');
        label.className = 'stat-label';
        label.textContent = 'regenerated';
        wrap.appendChild(label);
        if (added > 0) {
            const addSpan = document.createElement('span');
            addSpan.className = 'stat-add';
            addSpan.textContent = '+' + added;
            wrap.appendChild(addSpan);
        }
        return wrap;
    }

    if (record && record.action === 'delete') {
        const label = document.createElement('span');
        label.className = 'stat-del';
        label.textContent = 'delete';
        label.style.fontStyle = 'italic';
        wrap.appendChild(label);
        if (removed > 0) {
            const del = document.createElement('span');
            del.className = 'stat-del';
            del.textContent = '-' + removed;
            wrap.appendChild(del);
        }
        return wrap;
    }

    if (record && record.action === 'restore' && removed === 0) {
        const label = document.createElement('span');
        label.className = 'stat-add';
        label.textContent = 'restore';
        label.style.fontStyle = 'italic';
        wrap.appendChild(label);
        if (added > 0) {
            const addSpan = document.createElement('span');
            addSpan.className = 'stat-add';
            addSpan.textContent = '+' + added;
            wrap.appendChild(addSpan);
        }
        return wrap;
    }

    if (removed > 0) {
        const del = document.createElement('span');
        del.className = 'stat-del';
        del.textContent = '-' + removed;
        wrap.appendChild(del);
    }
    if (removed > 0 && added > 0) {
        const sep = document.createElement('span');
        sep.className = 'stat-sep';
        sep.textContent = ' / ';
        wrap.appendChild(sep);
    }
    if (added > 0) {
        const addSpan = document.createElement('span');
        addSpan.className = 'stat-add';
        addSpan.textContent = '+' + added;
        wrap.appendChild(addSpan);
    }

    return wrap;
}

// One row per role beneath the roles.json file row. Shows "ROLE: <name>"
// on the left and a colored action chip on the right (DELETE / RESTORE /
// MODIFY). Indented and slightly smaller so the visual hierarchy is clear.
function buildRoleChangeRow(roleChange) {
    const row = document.createElement('div');
    row.className = 'file-list-row';
    row.setAttribute('role', 'listitem');
    row.setAttribute('data-testid', 'file-list-role-change-row');
    row.style.paddingLeft = '24px';
    row.style.fontSize = '11px';

    const displayName = (roleChange && typeof roleChange.name === 'string' && roleChange.name)
        ? roleChange.name
        : ((roleChange && typeof roleChange.role_id === 'string') ? roleChange.role_id : '(unknown role)');
    const nameSpan = document.createElement('span');
    nameSpan.className = 'modal-file-name';
    nameSpan.textContent = 'ROLE: ' + displayName;
    nameSpan.title = (roleChange && typeof roleChange.role_id === 'string') ? roleChange.role_id : '';
    row.appendChild(nameSpan);

    const action = (roleChange && typeof roleChange.action === 'string') ? roleChange.action : '';
    const chip = document.createElement('span');
    chip.className = 'file-list-stats';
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

function buildRow(record, rowIndex) {
    const row = document.createElement('div');
    row.className = 'file-list-row';
    row.setAttribute('role', 'listitem');
    row.setAttribute('data-testid', 'file-list-row');
    if (typeof record.status === 'string') {
        row.setAttribute('data-status', record.status);
    }
    // S6c: mark protected (kept) rows for CSS targeting (the quiet left
    // accent rail in file-list.css) and for smoke-test / Phase C selectors.
    if (record && record.will_skip) {
        row.setAttribute('data-will-skip', 'true');
    }

    const fullPath = (record && typeof record.path === 'string')
        ? record.path : '(unknown file)';
    const displayName = fullPath.replace(/^.*[/\\]/, '') || fullPath;
    const pathSpan = document.createElement('span');
    pathSpan.className = 'modal-file-name';
    pathSpan.textContent = displayName;
    pathSpan.title = fullPath;
    pathSpan.setAttribute('aria-label', fullPath);
    row.appendChild(pathSpan);

    const stats = buildRowStats(record);
    if (isFailureLabel(record)) {
        const labelId = 'file-list-row-status-' + rowIndex;
        stats.id = labelId;
        row.setAttribute('aria-describedby', labelId);
    }
    row.appendChild(stats);

    return row;
}

// ----------------------------------------------------------------------
// Footer + expand-toggle rendering
// ----------------------------------------------------------------------

function buildExpandToggle(initiallyExpanded) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'file-list-expand-toggle';
    btn.setAttribute('data-testid', 'file-list-expand-toggle');
    btn.setAttribute('aria-expanded', initiallyExpanded ? 'true' : 'false');
    btn.textContent = initiallyExpanded ? 'Collapse' : 'Expand';
    return btn;
}

function buildFooter(records) {
    const footer = document.createElement('div');
    footer.className = 'file-list-footer';
    footer.setAttribute('data-testid', 'file-list-footer');
    footer.textContent = computeFooterText(records);
    return footer;
}

function buildEmptyState() {
    const empty = document.createElement('div');
    empty.className = 'file-list-empty';
    empty.setAttribute('data-testid', 'file-list-empty');
    empty.setAttribute('role', 'status');
    empty.textContent = 'No files affected.';
    return empty;
}

// ----------------------------------------------------------------------
// Public render
// ----------------------------------------------------------------------

// renderFileList(records, options)
//
// Options:
//   showFooter        -- boolean, default true. Suppress to embed the
//                        component somewhere the aggregate sentence is
//                        rendered separately.
//   initiallyExpanded -- boolean, default false. Mount in the expanded
//                        pose (no max-height cap).
//   maxRows           -- number, optional override of the visible-row
//                        budget. Applied as inline max-height in
//                        units of em on the container element.
function renderFileList(records, options) {
    const safeRecords = Array.isArray(records) ? records : [];
    const opts = options || {};
    const showFooter = opts.showFooter !== false;
    const initiallyExpanded = opts.initiallyExpanded === true;

    const root = document.createElement('div');
    root.className = 'file-list-root';
    root.setAttribute('data-testid', 'file-list-root');
    root.dataset.expanded = initiallyExpanded ? 'true' : 'false';

    const inScope = safeRecords.filter(isRecordInScope);

    if (inScope.length === 0) {
        // Empty state: single muted row instead of hiding the section
        // outright. Documented in the file-list guide's Design Decisions
        // section -- this choice keeps the modal coherent even when the
        // consumer cannot suppress the section ahead of time.
        root.appendChild(buildEmptyState());
        return root;
    }

    const container = document.createElement('div');
    container.className = 'file-list-container';
    container.setAttribute('role', 'list');
    container.setAttribute('data-testid', 'file-list-container');
    container.setAttribute('tabindex', '0');

    if (typeof opts.maxRows === 'number' && opts.maxRows > 0) {
        // Each row is ~1.6em tall in the default stylesheet; the override
        // converts a row-count budget into an em value for the
        // max-height inline style. The stylesheet's own default kicks
        // in when the override is absent.
        container.style.maxHeight = (opts.maxRows * 1.6) + 'em';
    }

    inScope.forEach(function (record, idx) {
        container.appendChild(buildRow(record, idx));
        // When the record carries per-role detail (roles.json), render one
        // indented sub-row per role beneath the file row so the user sees
        // role names and per-role actions instead of just "roles.json -10".
        const roleChanges = (record && Array.isArray(record.role_changes))
            ? record.role_changes : [];
        roleChanges.forEach(function (rc) {
            container.appendChild(buildRoleChangeRow(rc || {}));
        });
    });

    root.appendChild(container);

    if (inScope.length > (opts.maxRows || FILE_LIST_DEFAULT_MAX_ROWS) || initiallyExpanded) {
        // Render the toggle whenever there is a plausible reason to
        // surface the cap (the row count exceeds the visible budget,
        // or the caller pre-expanded the list and the user may want to
        // collapse it back).
        root.appendChild(buildExpandToggle(initiallyExpanded));
    }

    if (showFooter) {
        root.appendChild(buildFooter(safeRecords));
    }

    return root;
}

// ----------------------------------------------------------------------
// Behavior attachment (expand toggle)
// ----------------------------------------------------------------------

// Attach the click handler that toggles the expand/collapse state.
// Caller invokes this once after mounting the root into the DOM. The
// handler is idempotent: a second attach call on the same root is a
// no-op (a sentinel data attribute records prior attachment).
function attachFileListListeners(root) {
    if (!root || typeof root.querySelector !== 'function') return;
    if (root.dataset && root.dataset.fileListAttached === 'true') return;

    const toggle = root.querySelector('.file-list-expand-toggle');
    if (!toggle) {
        // No toggle was rendered (small list, no override). Mark the
        // root as attached so detach() has a symmetric sentinel.
        if (root.dataset) root.dataset.fileListAttached = 'true';
        return;
    }

    const handler = function (evt) {
        if (evt && typeof evt.preventDefault === 'function') {
            evt.preventDefault();
        }
        const currentlyExpanded = root.dataset.expanded === 'true';
        const nextExpanded = !currentlyExpanded;
        root.dataset.expanded = nextExpanded ? 'true' : 'false';
        toggle.setAttribute('aria-expanded', nextExpanded ? 'true' : 'false');
        toggle.textContent = nextExpanded ? 'Collapse' : 'Expand';
    };

    toggle.addEventListener('click', handler);
    // Stash the handler reference on the toggle so detach() can remove it
    // without re-deriving the closure.
    toggle.__fileListExpandHandler = handler;
    if (root.dataset) root.dataset.fileListAttached = 'true';
}

// Detach listeners (call before removing the root from the DOM).
function detachFileListListeners(root) {
    if (!root || typeof root.querySelector !== 'function') return;
    const toggle = root.querySelector('.file-list-expand-toggle');
    if (toggle && toggle.__fileListExpandHandler) {
        toggle.removeEventListener('click', toggle.__fileListExpandHandler);
        delete toggle.__fileListExpandHandler;
    }
    if (root.dataset) delete root.dataset.fileListAttached;
}

// ----------------------------------------------------------------------
// Module surface
// ----------------------------------------------------------------------

const RevertFileList = {
    render: renderFileList,
    attach: attachFileListListeners,
    detach: detachFileListListeners,
    _internals: {
        isRecordInScope: isRecordInScope,
        isWillRevertRecord: isWillRevertRecord,
        isWillSkipRecord: isWillSkipRecord,
        deriveRowLabel: deriveRowLabel,
        computeFooterText: computeFooterText,
        midPathTruncate: midPathTruncate,
        buildRowStats: buildRowStats,
    },
};

export {
    renderFileList,
    attachFileListListeners,
    detachFileListListeners,
    isRecordInScope,
    isWillRevertRecord,
    isWillSkipRecord,
    deriveRowLabel,
    buildRowStats,
    computeFooterText,
    midPathTruncate,
    RevertFileList,
};

if (typeof window !== 'undefined') {
    window.RevertFileList = RevertFileList;
}
