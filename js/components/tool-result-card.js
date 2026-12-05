/**
 * Tool Result Card -- Rebuild engine tool execution renderer
 *
 * Renders inline cards for every Rebuild SSE `tool_result` frame in the chat
 * history flow.  Cards transition through three states: loading (mounted at
 * tool_use), complete (resolved on tool_result success), failed (resolved on
 * tool_result with is_error=true).
 *
 * Rebuild payload shape (from rebuild_stream_client.js):
 *   tool_use_id  -- correlation key shared between tool_use and tool_result
 *   content      -- result text body (string; may be empty)
 *   is_error     -- boolean error flag
 *
 * Visual treatment: Tailwind utilities in the markup plus the stylesheet
 * `js/components/tool-result-card.css` (tokens, motion, reduced motion).
 * Shell cards (bash, powershell) take their title from tool-card-title.js.
 *
 * Public API (also available as window.ToolResultCardRenderer):
 *   renderToolResultCardHtml(spec)   -> HTML string
 *   mountToolResultCard(container, { toolUseId, toolName, toolInput, startedAt? })
 *                                    -> mounted card element (loading state;
 *                                       startedAt, a ms clock time, runs the timer)
 *   resolveToolResultCard(container, { toolUseId, content, isError })
 *                                    -> resolved card element or null
 */

// ============================================================================
// HTML escaping (independent of approval-card to keep modules decoupled).
// ============================================================================

function escapeCardHtml(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function escapeAttribute(value) {
    return escapeCardHtml(value);
}

// ============================================================================
// Tool name -> Font Awesome icon mapping.  Picks an icon based on intent;
// unmapped tools fall back to a generic gear glyph.
// ============================================================================

const TOOL_GLYPHS = {
    read_file: 'fa-file-lines',
    read: 'fa-file-lines',
    write_file: 'fa-pen-to-square',
    write: 'fa-pen-to-square',
    edit_file: 'fa-pen-ruler',
    edit: 'fa-pen-ruler',
    patch_file: 'fa-wand-magic-sparkles',
    create_file: 'fa-file-circle-plus',
    grep: 'fa-magnifying-glass',
    glob: 'fa-folder-tree',
    list_dir: 'fa-folder-open',
    execute_shell: 'fa-terminal',
    bash: 'fa-terminal',
    powershell: 'fa-terminal',
    web_search: 'fa-globe',
    execute_web_search: 'fa-globe',
    web_fetch: 'fa-cloud-arrow-down',
    fetch_url: 'fa-cloud-arrow-down',
    think: 'fa-brain',
};

function pickToolGlyph(toolName) {
    const normalized = String(toolName || '').toLowerCase().trim();
    return TOOL_GLYPHS[normalized] || 'fa-gear';
}

// ============================================================================
// Tool-specific key-parameter extraction (Wave3a-Ext): one human-relevant
// parameter per tool (path, command, pattern, query, URL); unmapped tools and
// missing values yield null and no row. bash / powershell rows come from
// tool-card-title.js when it is loaded (the "show all" command expander).
// ============================================================================

const KEY_PARAM_TABLE = {
    file_write: { label: 'PATH', fields: ['path'] },
    write_file: { label: 'PATH', fields: ['path'] },
    write: { label: 'PATH', fields: ['path'] },
    create_file: { label: 'PATH', fields: ['path'] },
    patch_file: { label: 'PATH', fields: ['path'] },
    file_read: { label: 'PATH', fields: ['path'] },
    read_file: { label: 'PATH', fields: ['path'] },
    read: { label: 'PATH', fields: ['path'] },
    file_edit: { label: 'PATH', fields: ['path'] },
    edit_file: { label: 'PATH', fields: ['path'] },
    edit: { label: 'PATH', fields: ['path'] },
    bash: { label: 'CMD', fields: ['command', 'cmd'] },
    powershell: { label: 'CMD', fields: ['command', 'cmd'] },
    execute_shell: { label: 'CMD', fields: ['command', 'cmd'] },
    run_command: { label: 'CMD', fields: ['command', 'cmd'] },
    grep: { label: 'PATTERN', fields: ['pattern', 'query', 'regex'] },
    grep_search: { label: 'PATTERN', fields: ['pattern', 'query', 'regex'] },
    file_search: { label: 'PATTERN', fields: ['pattern', 'query', 'regex'] },
    glob: { label: 'GLOB', fields: ['pattern', 'path'] },
    list_dir: { label: 'GLOB', fields: ['pattern', 'path'] },
    web_search: { label: 'QUERY', fields: ['query', 'q'] },
    execute_web_search: { label: 'QUERY', fields: ['query', 'q'] },
    web_fetch: { label: 'URL', fields: ['url'] },
    fetch_url: { label: 'URL', fields: ['url'] },
};

const KEY_PARAM_VALUE_LIMIT = 120;

function extractKeyParam(toolName, toolInput) {
    const normalized = String(toolName == null ? '' : toolName).toLowerCase().trim();
    const entry = KEY_PARAM_TABLE[normalized];
    if (!entry) return null;
    if (toolInput == null || typeof toolInput !== 'object') return null;
    for (const field of entry.fields) {
        const candidate = toolInput[field];
        if (typeof candidate !== 'string') continue;
        if (candidate.trim() === '') continue;
        return { label: entry.label, value: candidate };
    }
    return null;
}

function splitPath(rawPath) {
    // Split on the last `/` or `\` separator. Returns
    // `{ dirname: string, basename: string }`. A bare filename with no
    // separator yields `dirname = ''` and `basename = rawPath`.
    const str = String(rawPath);
    const lastFwd = str.lastIndexOf('/');
    const lastBack = str.lastIndexOf('\\');
    const lastSep = Math.max(lastFwd, lastBack);
    if (lastSep === -1) return { dirname: '', basename: str };
    return {
        dirname: str.slice(0, lastSep),
        basename: str.slice(lastSep + 1),
    };
}

function truncateValue(value, limit) {
    const str = String(value);
    if (str.length <= limit) return str;
    return str.slice(0, limit - 3) + '...';
}

function renderKeyParamRow(label, value, toolName) {
    if (label == null || value == null || String(value).length === 0) return '';

    const labelCls = 'shrink-0 text-[9px] font-mono uppercase tracking-widest px-1.5 py-0.5 rounded bg-white/8 text-zinc-400 border border-white/5';
    const escapedLabel = escapeCardHtml(label);

    // Q1: when the row is a PATH chip, the row itself becomes an interactive
    // role=button element so click + Enter + Space invoke the editor open
    // helper. Non-PATH rows (CMD / PATTERN / QUERY / URL) stay static -- they
    // do not target a file. Path chip attributes:
    //   - role="button" + tabindex="0"            keyboard reachability
    //   - aria-label="Open <basename> in editor"  screen-reader copy
    //   - data-trc-path-chip                      click delegation marker
    //   - data-testid="trc-path-chip"             §23.3 stable test anchor
    //   - data-trc-path                           full path payload, the
    //                                             handler reads this back
    //                                             via target.getAttribute
    const isPathChip = label === 'PATH';

    // Overflow containment (2026-07-22 fix): long values must never widen the
    // card or the chat column, at ANY pane width. The clamp is CSS-first and
    // container-relative (no fixed pixel widths) -- scoped rules live in
    // tool-result-card.css:
    //   PATH  -> .trc-path-value wrapper (flex:1, min-width:0, overflow:hidden)
    //            holding .trc-path-dir (LEADING ellipsis via direction:rtl so
    //            the filename END stays visible; the <bdi dir="ltr"> isolate
    //            keeps the path's internal character order intact) +
    //            .trc-path-base (max-width:100% last-resort clamp). The full
    //            path stays recoverable via the row title tooltip, selectable
    //            text, and the data-trc-path payload.
    //   other -> .trc-param-wrap (overflow-wrap:anywhere, max-width:100%,
    //            min-width:0) so commands/urls/free text wrap inside the card.
    let valueHtml;
    if (isPathChip) {
        const parts = splitPath(value);
        const escBase = escapeCardHtml(parts.basename);
        if (parts.dirname.length === 0) {
            // Bare filename: no dirname prefix.
            valueHtml = `<span class="trc-path-value"><span class="trc-path-base text-zinc-100 font-semibold font-mono text-[11px]">${escBase}</span></span>`;
        } else {
            const escDir = escapeCardHtml(parts.dirname);
            valueHtml = `<span class="trc-path-value"><span class="trc-path-dir text-zinc-500 font-mono text-[11px]"><bdi dir="ltr">${escDir}/</bdi></span><span class="trc-path-base text-zinc-100 font-semibold font-mono text-[11px]">${escBase}</span></span>`;
        }
    } else {
        const truncated = truncateValue(value, KEY_PARAM_VALUE_LIMIT);
        const escVal = escapeCardHtml(truncated);
        valueHtml = `<span class="trc-param-wrap text-zinc-200 font-mono text-[11px]">${escVal}</span>`;
    }

    if (isPathChip) {
        const parts = splitPath(value);
        const ariaName = parts.basename || String(value);
        const containerCls = 'trc-param-row trc-path-chip mt-2 px-3 py-1.5 rounded-md bg-black/30 border border-white/5 flex items-center gap-2 min-w-0 transition-colors duration-150 hover:bg-black/40 hover:border-white/10';
        return `
            <div class="${containerCls}"
                 data-param-tool="${escapeAttribute(toolName || '')}"
                 data-trc-path-chip
                 data-trc-path="${escapeAttribute(value)}"
                 data-testid="trc-path-chip"
                 role="button"
                 tabindex="0"
                 title="${escapeAttribute(value)}"
                 aria-label="Open ${escapeAttribute(ariaName)} in editor">
                <span class="${labelCls}">${escapedLabel}</span>
                ${valueHtml}
            </div>`;
    }

    const containerCls = 'trc-param-row mt-2 px-3 py-1.5 rounded-md bg-black/30 border border-white/5 flex items-center gap-2 min-w-0 transition-colors duration-150 hover:bg-black/40 hover:border-white/10';
    return `
            <div class="${containerCls}" data-param-tool="${escapeAttribute(toolName || '')}">
                <span class="${labelCls}">${escapedLabel}</span>
                ${valueHtml}
            </div>`;
}

// ============================================================================
// Result metadata badges (Wave3a-Ext).
//
// A small row of informational chips rendered beneath the output body for
// resolved cards (complete / failed states with non-blank content). Empty
// during loading or when the result body is blank.
// ============================================================================

function buildMetadataBadges(content, state) {
    if (state === 'loading') return '';
    if (content == null) return '';
    const str = String(content);
    if (str.trim() === '') return '';

    const charCount = str.length;
    const lineCount = str.split('\n').length;

    const chipCls = 'inline-flex items-center px-1.5 py-0.5 rounded-full bg-zinc-800/60 border border-zinc-700/40 text-[9px] font-mono text-zinc-400 tracking-wider transition-colors duration-150 hover:bg-zinc-800/80 hover:text-zinc-300';
    const chips = [];
    chips.push(`<span class="${chipCls}">${charCount} chars</span>`);
    if (lineCount > 1) {
        chips.push(`<span class="${chipCls}">${lineCount} lines</span>`);
    }

    return `
            <div class="trc-meta-row mt-1.5 flex items-center gap-1.5 flex-wrap">
                ${chips.join('\n                ')}
            </div>`;
}

// ============================================================================
// Output preview budget -- 5 lines or 320 chars, whichever shorter.  Anything
// longer gets a click-to-expand affordance via <details>.
// ============================================================================

const PREVIEW_LINE_BUDGET = 5;
const PREVIEW_CHAR_BUDGET = 320;

function isContentBlank(content) {
    return content == null || String(content).trim() === '';
}

function shouldCollapse(content) {
    if (isContentBlank(content)) return false;
    const lines = String(content).split('\n');
    if (lines.length > PREVIEW_LINE_BUDGET) return true;
    if (String(content).length > PREVIEW_CHAR_BUDGET) return true;
    return false;
}

function buildPreviewSlice(content) {
    const lines = String(content).split('\n');
    const previewLines = lines.slice(0, PREVIEW_LINE_BUDGET);
    let slice = previewLines.join('\n');
    if (slice.length > PREVIEW_CHAR_BUDGET) {
        slice = slice.slice(0, PREVIEW_CHAR_BUDGET);
    }
    return slice;
}

// ============================================================================
// Status-line copy + visual treatment per state.
// ============================================================================

function statusForState(state, isError) {
    if (isError) {
        return {
            label: 'Failed',
            iconClass: 'fa-circle-exclamation',
            tone: 'text-rose-300',
            chipBg: 'bg-rose-500/15',
            spinning: false,
        };
    }
    if (state === 'loading') {
        return {
            label: 'Running...',
            iconClass: 'fa-circle-notch fa-spin',
            tone: 'text-sky-300',
            chipBg: 'bg-sky-500/15',
            spinning: true,
        };
    }
    return {
        label: 'Complete',
        iconClass: 'fa-circle-check',
        tone: 'text-emerald-300',
        chipBg: 'bg-emerald-500/15',
        spinning: false,
    };
}

function frameForState(state, isError) {
    if (isError) {
        return {
            border: 'border-rose-500/50',
            bg: 'bg-rose-950/30',
            accent: 'text-rose-300',
            glow: 'hover:shadow-rose-500/20',
        };
    }
    if (state === 'loading') {
        return {
            border: 'border-sky-500/40',
            bg: 'bg-sky-950/25',
            accent: 'text-sky-200',
            glow: 'hover:shadow-sky-500/20',
        };
    }
    return {
        border: 'border-zinc-700/60',
        bg: 'bg-zinc-900/50',
        accent: 'text-zinc-200',
        glow: 'hover:shadow-emerald-500/10',
    };
}

// ============================================================================
// HTML composition.  Returns a string ready for insertAdjacentHTML.
// ============================================================================

function renderToolResultCardHtml(spec) {
    const toolUseId = String((spec && spec.toolUseId) || '');
    const toolName = String((spec && spec.toolName) || 'tool');
    const toolInput = spec ? spec.toolInput : null;
    const content = spec ? spec.content : '';
    const isError = !!(spec && spec.isError);
    const state = (spec && spec.state) || 'complete';

    // liveout-a: a shell card's title, command row and Stop word (js/components/tool-card-title.js).
    const tct = (typeof window !== 'undefined' && window.ToolCardTitle) || null;
    const status = statusForState(state, isError);
    if (tct) status.label = tct.statusLabel(toolName, state, isError, content, status.label);
    const frame = frameForState(state, isError);
    const titleHtml = tct && tct.renderTitleHtml({ toolName, toolInput, state, isError, content,
        startedAt: spec.startedAt, durationMs: spec.durationMs, accentClass: frame.accent }, escapeCardHtml);
    const glyph = pickToolGlyph(toolName);
    const blank = isContentBlank(content);
    const collapse = !isError && shouldCollapse(content);
    const previewText = blank ? '' : (collapse ? buildPreviewSlice(content) : String(content));

    const escapedToolName = escapeCardHtml(toolName);
    const escapedPreview = escapeCardHtml(previewText);
    const escapedFullContent = escapeCardHtml(blank ? '' : String(content));
    const escapedToolUseId = escapeAttribute(toolUseId);

    const dataState = isError ? 'failed' : state;

    // Wave3a-Ext: tool-specific param row (unmapped tools / missing values: no row).
    const keyParam = extractKeyParam(toolName, toolInput);
    const paramRow = titleHtml ? tct.renderCommandRowHtml(toolName, toolInput, escapeCardHtml)
        : (keyParam ? renderKeyParamRow(keyParam.label, keyParam.value, toolName) : '');
    const metaBadges = buildMetadataBadges(content, state);

    let bodyHtml;
    // Wave3e: tool-name-aware rich rendering. When the tool is `web_search`,
    // the resolved card carries a successful payload, AND the WebSearchResult
    // sub-component is loaded with content that parses as a valid envelope,
    // delegate the body to the rich renderer. Any precondition failure
    // (sub-component absent, malformed payload, wrong tool name, wrong state)
    // falls through to the existing body-branch chain below -- the host TRC
    // continues to own loading / failed / blank / collapsible / inline body
    // branches unconditionally.
    //
    // Wave3d-alpha (Task 4): a parallel rich-rendering branch for file
    // mutation tools (`file_edit`, `file_write`, and their alias families)
    // delegates to `window.FileDiffCardRenderer` when the resolved tool
    // result carries a parseable diff envelope. The branch admits both
    // `complete` and `failed` states because a partial diff payload may
    // accompany a failure -- the actual filter is the sub-component's
    // `canRender` gate, which returns false on `diff: null` (the common
    // failure shape). Null-diff envelopes therefore fall through cleanly
    // to the existing failed-text-body branch below where the summary text
    // remains readable to the user.
    const isFileEditOrWrite = (
        toolName === 'file_edit'
        || toolName === 'edit_file'
        || toolName === 'edit'
        || toolName === 'file_write'
        || toolName === 'write_file'
        || toolName === 'write'
        || toolName === 'create_file'
        || toolName === 'patch_file'
    );
    if (toolName === 'web_search'
        && state === 'complete'
        && !blank
        && typeof window !== 'undefined'
        && window.WebSearchResultCardRenderer
        && typeof window.WebSearchResultCardRenderer.canRender === 'function'
        && window.WebSearchResultCardRenderer.canRender(content)) {
        bodyHtml = window.WebSearchResultCardRenderer.renderHtml(content);
    } else if (isFileEditOrWrite
        && (state === 'complete' || state === 'failed')
        && !blank
        && typeof window !== 'undefined'
        && window.FileDiffCardRenderer
        && typeof window.FileDiffCardRenderer.canRender === 'function'
        && window.FileDiffCardRenderer.canRender(content)) {
        bodyHtml = window.FileDiffCardRenderer.renderHtml(content);
    } else if (state === 'complete' && !blank && typeof window !== 'undefined'
        && window.SearchHitsCard?.canRender?.(toolName, content)) { // clickopen: hits open their file
        bodyHtml = window.SearchHitsCard.renderHtml(toolName, content);
    } else if (state === 'loading') {
        // Loading state: do not render output body; status chip carries the spinner.
        // The empty-state copy is reserved for resolved-but-blank results, NEVER
        // for in-flight calls -- rendering "Tool returned no output" alongside the
        // Running... chip would falsely imply the tool already finished with no output.
        bodyHtml = '';
    } else if (blank && isError) {
        // Failed AND blank -- the tool errored without surfacing a message.  Use a
        // distinct error-tinted empty treatment so the user reads "the call failed
        // and produced no diagnostic" rather than the success-empty's "ran fine,
        // returned nothing".
        bodyHtml = `
            <div class="trc-empty trc-empty-error mt-2 flex items-center gap-2 px-3 py-2 rounded-md bg-rose-950/30 border border-dashed border-rose-500/40 text-[11px] text-rose-200 italic">
                <i class="fa-regular fa-circle-xmark text-rose-400"></i>
                <span>Tool failed without an error message</span>
            </div>`;
    } else if (blank) {
        // Resolved successfully but produced no output -- benign empty state.
        bodyHtml = `
            <div class="trc-empty mt-2 flex items-center gap-2 px-3 py-2 rounded-md bg-zinc-800/40 border border-dashed border-zinc-600/40 text-[11px] text-zinc-400 italic">
                <i class="fa-regular fa-circle text-zinc-500"></i>
                <span>Tool returned no output</span>
            </div>`;
    } else if (collapse) {
        // Collapsible long output -- preview visible, full content under <details>.
        const lineCount = String(content).split('\n').length;
        bodyHtml = `
            <div class="trc-output mt-2">
                <pre class="trc-preview m-0 px-3 py-2 rounded-md bg-black/40 border border-white/5 text-[11px] font-mono text-zinc-300 leading-relaxed whitespace-pre-wrap overflow-hidden">${escapedPreview}<span class="text-zinc-500"> ...</span></pre>
                <details class="trc-expand mt-1 group">
                    <summary class="cursor-pointer select-none px-3 py-1 text-[10px] font-mono uppercase tracking-wider text-zinc-400 hover:text-zinc-200 transition-colors flex items-center gap-1.5">
                        <i class="fa-solid fa-chevron-right text-[9px] transition-transform group-open:rotate-90"></i>
                        <span>Show full output (${lineCount} lines)</span>
                    </summary>
                    <pre class="trc-full mt-1 px-3 py-2 rounded-md bg-black/50 border border-white/5 text-[11px] font-mono text-zinc-200 leading-relaxed whitespace-pre-wrap max-h-80 overflow-y-auto">${escapedFullContent}</pre>
                </details>
            </div>`;
    } else if (isError) {
        // Error state: show error inline (do not collapse), with a left-accent bar.
        bodyHtml = `
            <div class="trc-output trc-output-error mt-2 px-3 py-2 rounded-md bg-rose-950/40 border-l-2 border-rose-400/70 border border-rose-500/30 text-[11px] font-mono text-rose-100 leading-relaxed whitespace-pre-wrap">${escapedFullContent}</div>`;
    } else {
        // Short successful output -- show inline.
        bodyHtml = `
            <div class="trc-output mt-2 px-3 py-2 rounded-md bg-black/40 border border-white/5 text-[11px] font-mono text-zinc-200 leading-relaxed whitespace-pre-wrap">${escapedFullContent}</div>`;
    }

    return `
        <div class="tool-result-card trc-card my-3 p-3 rounded-xl border ${frame.border} ${frame.bg} shadow-sm hover:shadow-lg ${frame.glow} transition-all duration-200 ease-out trc-enter"
             data-tool-use-id="${escapedToolUseId}"
             data-tool-name="${escapeAttribute(toolName)}"
             data-state="${dataState}"
             role="group"
             aria-label="Tool execution: ${escapedToolName}">
            <div class="trc-header flex items-center justify-between gap-3">
                <div class="trc-title flex items-center gap-2 min-w-0">
                    <span class="trc-glyph inline-flex items-center justify-center w-6 h-6 rounded-md bg-white/5 ${frame.accent} transition-colors duration-200">
                        <i class="fa-solid ${glyph} text-[12px]"></i>
                    </span>
                    ${titleHtml || `<span class="trc-name text-sm font-semibold tracking-tight ${frame.accent} truncate">${escapedToolName}</span>`}
                </div>
                <span class="trc-status inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full ${status.chipBg} ${status.tone} text-[10px] font-mono uppercase tracking-wider transition-colors duration-200">
                    <i class="fa-solid ${status.iconClass} text-[10px]"></i>
                    <span>${escapeCardHtml(status.label)}</span>
                </span>
            </div>
            ${paramRow}
            ${bodyHtml}
            ${metaBadges}
        </div>`;
}

// ============================================================================
// Mount + resolve helpers (correlated by tool_use_id). Styles: the static
// stylesheet tool-result-card.css (index.html); no runtime style injection.
// ============================================================================

function mountToolResultCard(container, spec) {
    if (!container || !spec || !spec.toolUseId) return null;
    const html = renderToolResultCardHtml({
        toolUseId: spec.toolUseId,
        toolName: spec.toolName,
        toolInput: spec.toolInput,
        content: '',
        isError: false,
        state: 'loading',
        startedAt: spec.startedAt,   // liveout-a: when the call began; absent -> no timer
    });
    container.insertAdjacentHTML('beforeend', html);
    const card = findCardByToolUseId(container, spec.toolUseId);
    stashCardMeta(card, spec);
    if (card && typeof window !== 'undefined' && window.ToolCardTitle) window.ToolCardTitle.startElapsedTicker(card, spec.startedAt);
    return card;
}

// Stash the tool metadata on the card so tool_use_id-only callers (onToolResult,
// pollHistory remount) can re-derive the param row; clickopen keeps the result
// too, so a path click opens a Read at its lines or an Edit as a diff.
function stashCardMeta(card, spec) {
    if (!card) return;
    if (spec.toolInput && typeof spec.toolInput === 'object') card.__trcToolInput = spec.toolInput;
    if (typeof spec.toolName === 'string' && spec.toolName.length > 0) card.__trcToolName = spec.toolName;
    if (spec.content != null && spec.content !== '') card.__trcContent = spec.content;
    if (typeof spec.durationMs === 'number') card.__trcDurationMs = spec.durationMs;
}

function resolveToolResultCard(container, payload) {
    if (!container || !payload || !payload.toolUseId) return null;
    const existing = findCardByToolUseId(container, payload.toolUseId);
    // Hotfix-1 (2026-05-02): callers that only carry the tool_use_id at resolve
    // time (app.js onToolResult; pollHistory remount) cannot re-supply toolName/
    // toolInput. Recover from the mount-time stash so the param row survives the
    // loading->complete/failed transition rather than disappearing.
    const stashedInput = existing && existing.__trcToolInput;
    const stashedName = existing && existing.__trcToolName;
    const spec = {
        toolUseId: payload.toolUseId,
        toolName: payload.toolName
            || stashedName
            || (existing && existing.getAttribute && existing.getAttribute('aria-label')
                ? extractToolNameFromAria(existing.getAttribute('aria-label'))
                : 'tool'),
        toolInput: payload.toolInput || stashedInput || null,
        content: payload.content == null ? '' : payload.content,
        isError: !!payload.isError,
        state: payload.isError ? 'failed' : 'complete',
        durationMs: (typeof window !== 'undefined' && window.ToolCardTitle) ? window.ToolCardTitle.finishElapsed(existing) : undefined,
    };

    if (existing && existing.parentNode) {
        // Replace the existing loading card in place by injecting the resolved
        // HTML adjacent then removing the old node.  This keeps DOM ordering
        // stable (the resolved card occupies the same slot in the chat flow).
        const html = renderToolResultCardHtml(spec);
        if (typeof existing.insertAdjacentHTML === 'function') {
            existing.insertAdjacentHTML('afterend', html);
        } else {
            container.insertAdjacentHTML('beforeend', html);
        }
        if (typeof existing.remove === 'function') {
            existing.remove();
        } else if (existing.parentNode && typeof existing.parentNode.removeChild === 'function') {
            existing.parentNode.removeChild(existing);
        }
        const resolvedCard = findCardByToolUseId(container, payload.toolUseId);
        // Propagate the stash to the new resolved card so subsequent re-resolves
        // (e.g., pollHistory mount->resolve cycles) keep the param row intact.
        stashCardMeta(resolvedCard, spec);
        return resolvedCard;
    }

    // No prior loading card -- mount a resolved card directly.
    const html = renderToolResultCardHtml(spec);
    container.insertAdjacentHTML('beforeend', html);
    const directCard = findCardByToolUseId(container, payload.toolUseId);
    stashCardMeta(directCard, spec);
    return directCard;
}

function findCardByToolUseId(container, toolUseId) {
    if (!container || !toolUseId) return null;
    const id = String(toolUseId);
    if (typeof container.querySelector === 'function') {
        // Browsers + the test DOM shim: prefer attribute selector if available;
        // fall back to scanning children when the shim doesn't support it.
        try {
            const direct = container.querySelector(`[data-tool-use-id="${cssEscape(id)}"]`);
            if (direct) return direct;
        } catch (_) { /* fall through to scan */ }
    }
    if (Array.isArray(container.children)) {
        for (const child of container.children) {
            if (child && typeof child.getAttribute === 'function') {
                if (child.getAttribute('data-tool-use-id') === id) return child;
            }
        }
    }
    return null;
}

function cssEscape(value) {
    // Minimal escape for use inside a CSS attribute selector.  Browsers expose
    // CSS.escape; provide a small fallback for non-browser test environments.
    if (typeof window !== 'undefined' && window.CSS && typeof window.CSS.escape === 'function') {
        return window.CSS.escape(value);
    }
    return String(value).replace(/(["'\\])/g, '\\$1');
}

function extractToolNameFromAria(label) {
    if (!label) return 'tool';
    const m = String(label).match(/Tool execution:\s*(.+)$/);
    return m ? m[1] : 'tool';
}

// ============================================================================
// Q1 -- Clickable path chips
//
// `openPathInEditor(path)` is the shared helper that bridges from a path-chip
// activation back into the editor pane. It is exposed on the module's window
// surface so file-diff-card.js can reuse it without duplicating the defensive
// scaffolding. The function is intentionally lenient: a non-string or empty
// path silently no-ops (defends against malformed data attributes); an absent
// `window.openFileInEditor` global produces a console warning rather than a
// throw (legacy contexts and isolated test harnesses must not break).
//
// `handleTrcPathChipActivation(evt)` is the single chip-activation routine
// for tool-result-card chips. The document-level click + keydown delegation
// installed by `installTrcPathChipDelegation()` walks up to the chip element
// (data-trc-path-chip) and forwards the synthetic event. The function is
// callable directly from the test harness so behavioral verification does
// not require the full document-event plumbing.
// ============================================================================

function openPathInEditor(path, chip) {
    if (typeof path !== 'string' || path.length === 0) return;
    if (typeof window === 'undefined') return;
    // clickopen: with the chip, the card's own tool decides how the file
    // opens -- a Read at its lines, an Edit / Write as a diff.
    if (chip && window.OpenFileAt && typeof window.OpenFileAt.openFromChip === 'function') {
        window.OpenFileAt.openFromChip(chip, path);
        return;
    }
    if (typeof window.openFileInEditor === 'function') {
        try {
            window.openFileInEditor(path);
        } catch (err) {
            if (typeof console !== 'undefined' && console.warn) {
                console.warn('[Q1] openFileInEditor threw for path:', path, err);
            }
        }
    } else if (typeof console !== 'undefined' && console.warn) {
        console.warn('[Q1] window.openFileInEditor unavailable; cannot open:', path);
    }
}

function findChipFromTarget(target, marker) {
    // Walk up from the event target to the nearest element carrying the
    // chip marker attribute. Defensive against text nodes (no getAttribute)
    // and detached subtrees. Returns null if no chip ancestor exists.
    let node = target;
    while (node && typeof node === 'object') {
        if (typeof node.hasAttribute === 'function' && node.hasAttribute(marker)) {
            return node;
        }
        if (typeof node.getAttribute === 'function' && node.getAttribute(marker) !== null) {
            return node;
        }
        node = node.parentNode || null;
    }
    return null;
}

function handleTrcPathChipActivation(evt) {
    if (!evt || !evt.target) return;
    const chip = findChipFromTarget(evt.target, 'data-trc-path-chip');
    if (!chip) return;
    if (evt.type === 'keydown') {
        const key = evt.key;
        // Activation keys per WAI-ARIA button pattern: Enter and Space.
        // Anything else (Tab, arrows, Escape) leaves browser defaults intact.
        if (key !== 'Enter' && key !== ' ' && key !== 'Spacebar') return;
        if (typeof evt.preventDefault === 'function') evt.preventDefault();
    }
    const path = chip.getAttribute('data-trc-path');
    openPathInEditor(path, chip);
}

function installTrcPathChipDelegation() {
    if (typeof document === 'undefined' || typeof document.addEventListener !== 'function') {
        return;
    }
    if (typeof window === 'undefined') return;
    if (window.__trcPathChipDelegationInstalled === true) return;
    window.__trcPathChipDelegationInstalled = true;
    document.addEventListener('click', handleTrcPathChipActivation);
    document.addEventListener('keydown', handleTrcPathChipActivation);
}


// ============================================================================
// Module surface
// ============================================================================

export {
    renderToolResultCardHtml,
    mountToolResultCard,
    resolveToolResultCard,
    openPathInEditor,
    handleTrcPathChipActivation,
};

if (typeof window !== 'undefined') {
    window.ToolResultCardRenderer = {
        renderToolResultCardHtml,
        mountToolResultCard,
        resolveToolResultCard,
        openPathInEditor,
        handleTrcPathChipActivation,
    };
    installTrcPathChipDelegation();
}
