/**
 * File Diff Card -- Rebuild engine rich rendering for file_edit / file_write
 *
 * Sub-component delegated from `tool-result-card.js` when a tool result
 * carries a parseable JSON envelope of the form:
 *
 *     {
 *         "summary": "<plain-text summary the host TRC used to render>",
 *         "diff": {
 *             "path": "...", "operation": "edit" | "write",
 *             "lines": [ ... DiffLine rows ... ],
 *             "old_line_count": int, "new_line_count": int,
 *             "is_create": bool
 *         },
 *         "session_id": "<opaque session identifier emitted by the backend tool>"
 *     }
 *
 * The envelope shape is produced by the backend tools at
 * `server/engine_rebuild/tools/file_edit.py` and `file_write.py` from the
 * provider-agnostic `FileDiff` schema in `tools/file_diff.py`.
 *
 * The host TRC continues to own card framing, status chip, header, and the
 * loading / failed-empty / blank / collapsible / inline body branches. This
 * sub-component owns one branch only: the rich rendering of a successful
 * (or failed-but-still-with-diff) file mutation.
 *
 * Public surface (also exposed on `window.FileDiffCardRenderer`):
 *   canRender(content: string): boolean
 *     -- true iff `content` JSON-parses to an object whose shape matches
 *        the envelope contract above. Pure function; no DOM mutation.
 *   renderHtml(content: string): string
 *     -- produces the rich card HTML string. Pre-condition: canRender(content)
 *        is true. Behavior on a false precondition is an empty string.
 *
 * Class naming: every rule is rooted at `.file-diff-card` (alias `.fdc-root`).
 * Helper functions and CSS tokens use the `fdc` / `--fdc-*` prefix so a
 * future peer renderer cannot collide.
 *
 * Wave 3d-beta-i Task 4 populates the reserved footer slot with a revert
 * affordance: a counter-clockwise glyph button that gates behind an inline
 * confirmation surface (NEVER a modal -- modals are heavier UX than this
 * card surface warrants), kicks off a POST to T3's /api/engine-rebuild/
 * revert/last endpoint, and then either transitions the card root to a
 * muted reverted-state visual via `data-fdc-state="reverted"` or surfaces
 * one of the kind-specific failure states (out-of-band block UI for
 * `hash_mismatch`, "File no longer exists" for `file_missing`, generic
 * inline error + Retry for `internal` / `atomic_write_failed`, muted
 * "Already reverted" for `no_history`). The state machine is exposed
 * synchronously via `applyRevertAction(rootEl, action, options)` so a
 * test harness can drive transitions with a mock fetch + synthetic DOM,
 * and a single document-level click delegation handles production routing
 * without requiring the host TRC to wire per-card listeners.
 *
 * Sprint 12 Wave 3 Task 3-1: decomposed per S9 hard ceiling.
 *   Revert surface renderers + state machine helpers ->
 *     js/components/file-diff-card-revert-state.js
 *   Revert request body (tool_use_id) + refusal sentence surface ->
 *     js/components/file-diff-card-revert-request.js
 *   Path chip activation + click delegation ->
 *     js/components/file-diff-card-path-chips.js
 */

import {
    fdcRenderRevertSlot,
    fdcGetFooterEl,
    fdcSetFooterHtml,
    fdcRenderRevertButtonHtml,
    fdcRenderConfirmHtml,
    fdcBuildCardPreviewPayload,
    fdcResolveConsumer,
} from './file-diff-card-revert-state.js';

import {
    fdcApplyRevertResponse,
    fdcCommitRevertRequest,
} from './file-diff-card-revert-request.js';

import {
    handleFdcPathChipActivation,
    fdcInstallPathChipDelegation,
    fdcInstallClickDelegation,
} from './file-diff-card-path-chips.js';


// ============================================================================
// HTML escape primitives -- self-contained per the dispatch contract; the
// peer modules (tool-result-card, web-search-result-card) keep their own
// copies for the same reason.
// ============================================================================

function fdcEscapeHtml(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function fdcEscapeAttr(value) {
    return fdcEscapeHtml(value);
}


// ============================================================================
// Path split for visual hierarchy
//
// Foreground the basename, mute the dirname. Mirrors the host TRC's PATH
// chip treatment so the file-path cell across the two surfaces feels
// continuous to the user.
// ============================================================================

function fdcSplitPath(rawPath) {
    const str = String(rawPath == null ? '' : rawPath);
    if (str.length === 0) return { dirname: '', basename: '' };
    const lastFwd = str.lastIndexOf('/');
    const lastBack = str.lastIndexOf('\\');
    const lastSep = Math.max(lastFwd, lastBack);
    if (lastSep === -1) return { dirname: '', basename: str };
    return {
        dirname: str.slice(0, lastSep),
        basename: str.slice(lastSep + 1),
    };
}


// ============================================================================
// Line counting -- additions vs. deletions (excluding hunk headers + context)
//
// The header band exposes a "+A -B" summary. Counts come from a single pass
// across the diff body; cheap given the sizes diffs typically reach.
// ============================================================================

function fdcCountLines(lines) {
    let additions = 0;
    let deletions = 0;
    for (const line of lines) {
        if (line === null || typeof line !== 'object') continue;
        if (line.kind === 'addition') {
            additions += 1;
        } else if (line.kind === 'deletion') {
            deletions += 1;
        }
    }
    return { additions: additions, deletions: deletions };
}


// ============================================================================
// Operation chip class derivation
//
// CREATE supersedes the operation tag when is_create=True regardless of the
// underlying "edit" / "write". Creation is the more meaningful semantic for
// the user; it implies the green palette dominates and the old-lineno gutter
// collapses.
// ============================================================================

function fdcOperationChipClass(operation, isCreate) {
    if (isCreate) return 'fdc-chip--create';
    if (operation === 'edit') return 'fdc-chip--edit';
    if (operation === 'write') return 'fdc-chip--write';
    return 'fdc-chip--default';
}

function fdcOperationChipLabel(operation, isCreate) {
    if (isCreate) return 'CREATE';
    if (operation === 'edit') return 'EDIT';
    if (operation === 'write') return 'WRITE';
    return String(operation || 'CHANGE').toUpperCase();
}


// ============================================================================
// canRender -- envelope-shape gate
//
// Tolerant validator. Returns false on any structural mismatch; rendering
// is then handed off to the host TRC's existing text-body branch. The
// per-line shape inside `lines[]` is not exhaustively validated here -- the
// renderer applies defensive coercion per line so a single malformed entry
// does not poison the whole card. The required-field set mirrors the
// backend's `FileDiff.from_json` envelope contract.
// ============================================================================

function canRender(content) {
    if (typeof content !== 'string') return false;
    if (content.trim() === '') return false;
    let parsed;
    try {
        parsed = JSON.parse(content);
    } catch (_) {
        return false;
    }
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
        return false;
    }
    if (typeof parsed.summary !== 'string') return false;
    const diff = parsed.diff;
    if (diff === null || diff === undefined) return false;
    if (typeof diff !== 'object' || Array.isArray(diff)) return false;
    if (typeof diff.path !== 'string') return false;
    if (typeof diff.operation !== 'string') return false;
    if (diff.operation !== 'edit' && diff.operation !== 'write') return false;
    if (!Array.isArray(diff.lines)) return false;
    if (typeof diff.old_line_count !== 'number') return false;
    if (typeof diff.new_line_count !== 'number') return false;
    if (typeof diff.is_create !== 'boolean') return false;
    return true;
}


// ============================================================================
// Hunk-header line composition
//
// The full literal `@@ -A,B +C,D @@` text is preserved (this is how the line
// itself self-identifies its kind) and rendered with an amber accent so the
// hunk boundary reads at-a-glance.
// ============================================================================

function fdcRenderHunkHeader(line) {
    const escText = fdcEscapeHtml(line.text || '');
    return ''
        + '<div class="fdc-line fdc-line--hunk" role="row">'
        +     '<span class="fdc-gutter fdc-gutter--old" aria-hidden="true"></span>'
        +     '<span class="fdc-gutter fdc-gutter--new" aria-hidden="true"></span>'
        +     '<span class="fdc-line__marker fdc-line__marker--hunk" aria-hidden="true">'
        +         '<i class="fa-solid fa-grip-lines"></i>'
        +     '</span>'
        +     '<span class="fdc-line__text fdc-line__text--hunk">' + escText + '</span>'
        + '</div>';
}


// ============================================================================
// Body line composition
//
// Two gutter columns (old, new) + marker glyph (+/-/space) + monospace text
// content. Empty `text` is preserved as a non-breaking space so a blank
// addition/deletion does not visually collapse the row's vertical rhythm.
// `is_create=true` callers may suppress the old-side gutter via a parent
// modifier class; the per-line markup remains the same.
// ============================================================================

function fdcRenderDiffLine(line) {
    const kind = String(line && line.kind ? line.kind : 'context');
    let modifier = 'fdc-line--context';
    let marker = ' ';
    let markerCls = 'fdc-line__marker--context';
    if (kind === 'addition') {
        modifier = 'fdc-line--add';
        marker = '+';
        markerCls = 'fdc-line__marker--add';
    } else if (kind === 'deletion') {
        modifier = 'fdc-line--del';
        marker = '-';
        markerCls = 'fdc-line__marker--del';
    }

    const oldNo = (line && (line.old_lineno !== null && line.old_lineno !== undefined))
        ? String(line.old_lineno)
        : '·';   // middle-dot keeps gutter rhythm without ASCII period weight
    const newNo = (line && (line.new_lineno !== null && line.new_lineno !== undefined))
        ? String(line.new_lineno)
        : '·';

    // Treat an empty string as a non-breaking space so the line does not
    // collapse to zero height visually -- preserves vertical rhythm.
    const rawText = (line && typeof line.text === 'string') ? line.text : '';
    const safeText = rawText.length === 0 ? ' ' : fdcEscapeHtml(rawText);

    return ''
        + '<div class="fdc-line ' + modifier + '" role="row">'
        +     '<span class="fdc-gutter fdc-gutter--old" aria-hidden="true">' + fdcEscapeHtml(oldNo) + '</span>'
        +     '<span class="fdc-gutter fdc-gutter--new" aria-hidden="true">' + fdcEscapeHtml(newNo) + '</span>'
        +     '<span class="fdc-line__marker ' + markerCls + '" aria-hidden="true">' + marker + '</span>'
        +     '<span class="fdc-line__text">' + safeText + '</span>'
        + '</div>';
}


// ============================================================================
// Diff body composition with collapse affordance
//
// Diffs longer than COLLAPSE_THRESHOLD show COLLAPSE_VISIBLE lines inline
// followed by a `<details>` element with the remaining lines. The `<details>`
// summary uses a chevron that rotates on `:open` to mirror the host TRC's
// expand pattern -- continuity with the surrounding chrome reduces the
// learning surface for the user.
// ============================================================================

const COLLAPSE_THRESHOLD = 12;
const COLLAPSE_VISIBLE = 8;

function fdcRenderLine(line) {
    if (line === null || typeof line !== 'object') return '';
    if (line.kind === 'hunk_header') return fdcRenderHunkHeader(line);
    return fdcRenderDiffLine(line);
}

function fdcRenderDiffBody(lines, isCreate) {
    const total = lines.length;
    if (total === 0) {
        // No-changes case is handled by the empty-state branch in renderHtml;
        // defensive empty rendering here keeps the body composer pure.
        return '';
    }

    const bodyClasses = ['fdc-body'];
    if (isCreate) bodyClasses.push('fdc-body--is-create');

    if (total <= COLLAPSE_THRESHOLD) {
        const rows = lines.map(fdcRenderLine).join('');
        return ''
            + '<div class="' + bodyClasses.join(' ') + '" role="table" aria-label="File diff">'
            +     rows
            + '</div>';
    }

    const head = lines.slice(0, COLLAPSE_VISIBLE).map(fdcRenderLine).join('');
    const tail = lines.slice(COLLAPSE_VISIBLE).map(fdcRenderLine).join('');
    const tailCount = total - COLLAPSE_VISIBLE;

    return ''
        + '<div class="' + bodyClasses.join(' ') + '" role="table" aria-label="File diff">'
        +     head
        +     '<details class="fdc-expand">'
        +         '<summary class="fdc-expand__summary">'
        +             '<i class="fa-solid fa-chevron-right fdc-expand__chevron" aria-hidden="true"></i>'
        +             '<span class="fdc-expand__label">Show full diff</span>'
        +             '<span class="fdc-expand__count">' + fdcEscapeHtml(String(tailCount)) + ' more lines</span>'
        +         '</summary>'
        +         '<div class="fdc-expand__body">' + tail + '</div>'
        +     '</details>'
        + '</div>';
}


// ============================================================================
// Empty-state composition
//
// When the diff body is empty (no-op file_edit, e.g. old_str equals new_str
// or pre/post content is identical), present a designed visual rather than
// a blank container. Echoes the path so the user can confirm which file the
// "no change" verdict was reached against.
// ============================================================================

function fdcRenderEmptyState(diff) {
    const split = fdcSplitPath(diff.path);
    const escDir = fdcEscapeHtml(split.dirname);
    const escBase = fdcEscapeHtml(split.basename);
    const dirHtml = split.dirname.length > 0
        ? '<span class="fdc-empty__dir">' + escDir + '/</span>'
        : '';
    return ''
        + '<div class="fdc-empty" role="status">'
        +     '<div class="fdc-empty__glyph" aria-hidden="true">'
        +         '<i class="fa-regular fa-circle-check"></i>'
        +     '</div>'
        +     '<div class="fdc-empty__copy">'
        +         '<div class="fdc-empty__title">No changes produced</div>'
        +         '<div class="fdc-empty__hint">' + dirHtml + '<span class="fdc-empty__base">' + escBase + '</span> is unchanged.</div>'
        +     '</div>'
        + '</div>';
}


// ============================================================================
// Header composition
//
// Three cells: file-path treatment (dirname muted, basename foregrounded);
// operation chip (CREATE / EDIT / WRITE with semantic accent); line-counts
// summary (+A -B). The line-counts cell uses the success/error semantic
// colors so a deletion-heavy diff reads at a glance.
// ============================================================================

function fdcRenderHeader(diff, counts) {
    const split = fdcSplitPath(diff.path);
    const escDir = fdcEscapeHtml(split.dirname);
    const escBase = fdcEscapeHtml(split.basename);
    const escFullPath = fdcEscapeAttr(diff.path);
    const dirHtml = split.dirname.length > 0
        ? '<span class="fdc-path__dir" title="' + fdcEscapeAttr(split.dirname) + '">' + escDir + '/</span>'
        : '';

    const chipCls = fdcOperationChipClass(diff.operation, diff.is_create);
    const chipLabel = fdcOperationChipLabel(diff.operation, diff.is_create);

    // Counts cell -- show only non-zero sides so a pure-creation diff reads
    // "+N" without a misleading "-0" stub.
    const addsHtml = counts.additions > 0
        ? '<span class="fdc-counts__add">+' + fdcEscapeHtml(String(counts.additions)) + '</span>'
        : '';
    const delsHtml = counts.deletions > 0
        ? '<span class="fdc-counts__del">-' + fdcEscapeHtml(String(counts.deletions)) + '</span>'
        : '';
    const countsInner = (addsHtml || delsHtml) ? (addsHtml + delsHtml) : '<span class="fdc-counts__zero">0</span>';

    // Q1: header path-cell becomes an interactive role=button so click +
    // Enter + Space invoke the editor open helper (parallel to the host TRC
    // PATH chip). Attribute set:
    //   - role="button" + tabindex="0"            keyboard reachability
    //   - aria-label="Open <basename> in editor"  screen-reader copy
    //   - data-fdc-path-chip                      click delegation marker
    //   - data-testid="fdc-path-chip"             S23.3 stable test anchor
    //   - data-fdc-path                           full path payload (the
    //                                             attribute already exists
    //                                             on the root for revert
    //                                             coordination; we mirror
    //                                             it onto the cell so the
    //                                             chip handler can resolve
    //                                             without a parent walk)
    const ariaName = split.basename || (diff.path || '');

    return ''
        + '<div class="fdc-header">'
        +     '<div class="fdc-header__path-cell"'
        +          ' title="' + escFullPath + '"'
        +          ' role="button"'
        +          ' tabindex="0"'
        +          ' data-fdc-path-chip'
        +          ' data-fdc-path="' + escFullPath + '"'
        +          ' data-testid="fdc-path-chip"'
        +          ' aria-label="Open ' + fdcEscapeAttr(ariaName) + ' in editor">'
        +         '<span class="fdc-header__glyph" aria-hidden="true">'
        +             '<i class="fa-regular fa-file-code"></i>'
        +         '</span>'
        +         '<span class="fdc-path">'
        +             dirHtml
        +             '<span class="fdc-path__base">' + escBase + '</span>'
        +         '</span>'
        +     '</div>'
        +     '<div class="fdc-header__meta">'
        +         '<span class="fdc-counts" aria-label="line changes">' + countsInner + '</span>'
        +         '<span class="fdc-chip ' + chipCls + '">'
        +             '<span class="fdc-chip__dot" aria-hidden="true"></span>'
        +             '<span class="fdc-chip__label">' + fdcEscapeHtml(chipLabel) + '</span>'
        +         '</span>'
        +     '</div>'
        + '</div>';
}


// ============================================================================
// renderHtml -- top-level composition
//
// Composition order:
//   1. Disambiguating root with data-fdc-operation attribute (drives the
//      accent rail color via attribute selectors in the stylesheet).
//   2. Header band (path / counts / operation chip).
//   3. Body (diff lines OR empty state, mutually exclusive).
//   4. Footer slot reserved for Wave 3d-beta revert affordance; rendered
//      empty here so 3d-beta can append the button without restructuring.
//
// Pre-condition: canRender(content) returned true. Defensive fallbacks
// (parse error, missing diff) still produce an empty string so a stale
// caller cannot corrupt the host TRC body branch.
// ============================================================================

function renderHtml(content, options) {
    let envelope;
    try {
        envelope = JSON.parse(content);
    } catch (_) {
        return '';
    }
    if (envelope === null || typeof envelope !== 'object') return '';
    const diff = envelope.diff;
    if (diff === null || typeof diff !== 'object') return '';
    const sessionId = (typeof envelope.session_id === 'string') ? envelope.session_id : '';

    const lines = Array.isArray(diff.lines) ? diff.lines : [];
    const counts = fdcCountLines(lines);
    const isCreate = !!diff.is_create;

    const headerHtml = fdcRenderHeader(diff, counts);
    const bodyHtml = lines.length === 0
        ? fdcRenderEmptyState(diff)
        : fdcRenderDiffBody(lines, isCreate);

    // Footer slot population: only when the wrapping tool result is
    // `state === 'complete'` (the default; TRC's existing 1-arg call
    // chain preserves this and so the production path renders the
    // revert button on every successfully resolved file_edit / file_write
    // card). Failed-state envelopes that nevertheless carry a non-null
    // diff (rare) get an empty footer -- there is no successful pre-edit
    // hash to roll back to.
    const state = (options && typeof options.state === 'string') ? options.state : 'complete';
    const showRevert = state === 'complete';
    const footerHtml = showRevert
        ? fdcRenderRevertSlot(diff)
        : '<div class="fdc-footer" data-fdc-slot="revert" aria-hidden="true"></div>';

    const operationAttr = fdcEscapeAttr(isCreate ? 'create' : (diff.operation || 'change'));
    // The revert state machine attaches the diff path to the root via
    // a data attribute so click delegation can recover the path without
    // re-parsing the envelope. JSON-encode the diff path so embedded
    // quotes round-trip safely.
    const pathAttr = fdcEscapeAttr(diff.path || '');

    return ''
        + '<div class="file-diff-card fdc-root" data-fdc-operation="' + operationAttr + '"'
        +      ' data-fdc-path="' + pathAttr + '"'
        +      ' data-fdc-operation-label="' + fdcEscapeAttr(diff.operation || 'change') + '"'
        +      ' data-fdc-session-id="' + fdcEscapeAttr(sessionId) + '">'
        +     headerHtml
        +     bodyHtml
        +     footerHtml
        + '</div>';
}


// ============================================================================
// fdcOpenRevertPreviewModal -- Variant 4 modal gated confirmation
//
// Sprint 12 Wave 2 Task 2-6 retrofit: opens the shared RevertPreviewModal
// (variant: "card") as the gated confirmation surface. On user Confirm,
// folds back to the existing 'commit' action which POSTs to the legacy
// /api/engine-rebuild/revert/last endpoint preserved by Wave 1A dual-path
// coexistence (engine-rebuild-revert.md "Dual-path coexistence" section).
// On Cancel, no state change -- the card returns to its idle Revert button.
//
// Backward-compat fallback: when window.RevertPreviewModal is not available
// (test harness without the modal loaded, legacy script load order), falls
// through to the inline 'show-confirm' surface so the user-visible action
// remains gated. event_type="revert" for the card scope is emitted on both
// paths -- legacy /revert/last via persist_ide_event, and (when later wired)
// /execute via _emit_composite_event line ~614 in
// server/routes/engine_rebuild_revert.py: `event_type = "revert" if
// scope == "card" else scope`.
// ============================================================================

function fdcOpenRevertPreviewModal(rootEl, opts) {
    const consumer = fdcResolveConsumer(opts);
    if (consumer === null) {
        const footerEl = fdcGetFooterEl(rootEl);
        fdcSetFooterHtml(footerEl, fdcRenderConfirmHtml(rootEl), 'confirm');
        return;
    }
    const payload = fdcBuildCardPreviewPayload(rootEl);
    const trigger = (rootEl && typeof rootEl.querySelector === 'function')
        ? rootEl.querySelector('.fdc-revert-btn')
        : null;
    consumer({
        payload: payload,
        trigger: trigger,
        onConfirm: function () { applyRevertAction(rootEl, 'commit', opts); },
        onCancel: function () { /* no-op; card stays idle */ },
    });
}


// ============================================================================
// applyRevertAction -- state-machine driver
//
// Synchronous (or async-on-commit) helper that mutates the rendered card
// in place to advance through the revert state machine. The single entry
// point is the action verb; callers do NOT manipulate the footer slot
// directly because the visual-state contract is owned here.
//
// Actions:
//   'show-confirm'    idle  -> confirmation surface
//   'cancel'          confirm -> idle (default revert button)
//   'commit'          confirm -> loading + POST; resolve to 'response' on
//                     network completion. Returns a Promise that resolves
//                     once the response handler has run.
//   'response'        loading -> kind-specific terminal surface
//   'dismiss-block'   block / file_missing -> idle (default revert button)
//   'retry'           generic-error -> confirm again (re-enters the loop)
//
// Options:
//   options.fetch      override fetch for tests
//   options.sessionId  inject a session id directly (test or future extension)
//   options.response   pre-resolved response payload (drives 'response')
//
// session_id resolution order (fdcGetSessionId):
//   1. options.sessionId -- non-empty string wins immediately (test injection)
//   2. rootEl's data-fdc-session-id attribute -- set by renderHtml from
//      envelope.session_id; absent or empty for legacy envelopes predating
//      Hotfix-7.
//   3. '' (empty string) -- clean fallback; server treats '' as a session-
//      lookup miss and responds with an appropriate kind-specific error.
// ============================================================================

function applyRevertAction(rootEl, action, options) {
    const opts = options || {};
    const footerEl = fdcGetFooterEl(rootEl);
    if (!footerEl) {
        // Root has no footer slot; nothing to do (defensive: a caller
        // outside the file-diff-card lifecycle should never reach here).
        return;
    }

    // Hotfix-10 stale-card guard.
    //
    // When a sibling card on the same path appears later in the chat
    // history, this card's edit is no longer the most-recent one for that
    // path. The backend's revert_last operation is path+session keyed and
    // pops the LATEST record for the (session, path) tuple, so clicking
    // Revert on an older card would silently revert a NEWER card's edit.
    //
    // The post-render staleness walk in app.js sets data-fdc-stale="true"
    // on every card EXCEPT the latest per path; the matching CSS rule
    // disables the visual affordance + sets cursor:not-allowed. This guard
    // is the second line of defense for paths the CSS cannot intercept
    // (keyboard activation, accessibility tooling, programmatic dispatch).
    //
    // Sprint 12 Wave 2 Task 2-6 retrofit: 'show-preview-modal' is the new
    // primary entry from the production button click; it opens the shared
    // Variant 4 RevertPreviewModal in place of the prior inline confirm
    // surface. 'show-confirm' is preserved for keyboard / programmatic
    // callers that need the inline path (the modal is not always reachable
    // in a headless harness, and the inline surface is also the fallback
    // when window.RevertPreviewModal is not loaded). Both actions are
    // gated by the stale guard.
    if (action === 'show-confirm' || action === 'show-preview-modal' || action === 'commit') {
        if (rootEl && typeof rootEl.getAttribute === 'function'
            && rootEl.getAttribute('data-fdc-stale') === 'true') {
            return;
        }
    }

    if (action === 'show-preview-modal') {
        // Open the shared RevertPreviewModal (Variant 4 -- card scope) as
        // the gated confirmation surface. On user Confirm, fold back to
        // the existing 'commit' action which POSTs to the legacy
        // /api/engine-rebuild/revert/last endpoint preserved by Wave 1A
        // dual-path coexistence (engine-rebuild-revert.md "Dual-path
        // coexistence" section). On Cancel, no state change -- the card
        // returns to its idle Revert button.
        //
        // Backward-compat fallback: when window.RevertPreviewModal is not
        // available (test harness without the modal loaded, legacy script
        // load order), fall through to the inline 'show-confirm' surface
        // so the user-visible action remains gated.
        return fdcOpenRevertPreviewModal(rootEl, opts);
    }

    if (action === 'show-confirm') {
        fdcSetFooterHtml(footerEl, fdcRenderConfirmHtml(rootEl), 'confirm');
        return;
    }
    if (action === 'cancel' || action === 'dismiss-block' || action === 'retry') {
        // 'retry' folds back to confirmation rather than re-firing the
        // POST blindly: the user has just seen an error, so re-confirming
        // their intent is the safer UX path.
        if (action === 'retry') {
            fdcSetFooterHtml(footerEl, fdcRenderConfirmHtml(rootEl), 'confirm');
        } else {
            fdcSetFooterHtml(footerEl, fdcRenderRevertButtonHtml(), 'idle');
        }
        return;
    }
    if (action === 'response') {
        fdcApplyRevertResponse(rootEl, footerEl, opts.response || {});
        return;
    }
    if (action === 'commit') {
        return fdcCommitRevertRequest(rootEl, footerEl, opts);
    }
    // Unknown action -- silent no-op; never throw from a UI helper.
}


// ============================================================================
// Module surface
// ============================================================================

export {
    canRender,
    renderHtml,
    applyRevertAction,
    handleFdcPathChipActivation,
    fdcOpenRevertPreviewModal,
    fdcBuildCardPreviewPayload,
};

if (typeof window !== 'undefined') {
    window.FileDiffCardRenderer = {
        canRender: canRender,
        renderHtml: renderHtml,
        applyRevertAction: applyRevertAction,
        handleFdcPathChipActivation: handleFdcPathChipActivation,
        fdcOpenRevertPreviewModal: fdcOpenRevertPreviewModal,
        fdcBuildCardPreviewPayload: fdcBuildCardPreviewPayload,
    };
    // Wire production click delegation once per page load. The guard
    // inside fdcInstallClickDelegation makes a re-eval (dev hot-reload,
    // test harness re-load) a no-op. The path-chip delegation is a
    // separate listener with its own global guard to keep the revert
    // state machine and the path-chip activation cleanly decoupled.
    fdcInstallClickDelegation();
    fdcInstallPathChipDelegation();
}
