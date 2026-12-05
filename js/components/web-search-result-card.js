/**
 * Web Search Result Card -- Rebuild engine rich rendering for web_search tools
 *
 * Sub-component delegated from `tool-result-card.js` when a tool result
 * carries a parseable `WebSearchResult` JSON envelope produced by the
 * provider-agnostic backend at `server/engine_rebuild/tools/web_search_result.py`.
 *
 * The host TRC owns card framing, status chip, header, and the loading /
 * failed-empty / blank / collapsible / inline-error / inline-success body
 * branches. This sub-component owns ONE branch: the rich rendering of a
 * resolved successful web-search payload with a synthesized answer block,
 * a clickable list of source rows, and a provider-attribution chip.
 *
 * The sub-component renders NOTHING for loading or failed states -- the
 * host TRC retains those. Falling through to the host's text-body branch
 * on parse failure is the contract; this module never partially-renders
 * a broken card.
 *
 * Public surface (also exposed on `window.WebSearchResultCardRenderer`):
 *   canRender(content: string): boolean
 *     -- true iff `content` JSON-parses to an object with the required
 *        envelope fields (query, sources, provider). Pure function.
 *   renderHtml(content: string): string
 *     -- produces the rich card HTML string. Pre-condition: canRender(content)
 *        is true; behavior on a false precondition is undefined output.
 *
 * Naming convention: every class name is rooted at `.web-search-result-card`
 * (with the explicit `-result-` segment). The Stable engine uses
 * `.web-search-card` and `.web-search-citations` for an unrelated rendering
 * surface; collision is forbidden by ADR + dispatch contract.
 */


// ============================================================================
// HTML escape primitives -- decoupled from peer modules so this file remains
// self-contained.
// ============================================================================

function wsrcEscapeHtml(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function wsrcEscapeAttr(value) {
    return wsrcEscapeHtml(value);
}


// ============================================================================
// URL hygiene
//
// Allow-list approach: only http: and https: schemes ever survive into a
// rendered href. Any other scheme (javascript:, data:, vbscript:, file:,
// blob:, mailto:, etc.) is replaced with a safe `#` sentinel so the
// browser cannot follow the link. The original URL text remains visible
// so the user can see what was filtered, but no clickable navigation
// occurs.
// ============================================================================

function wsrcSafeHref(rawUrl) {
    if (typeof rawUrl !== 'string') return '#';
    const trimmed = rawUrl.trim();
    if (trimmed.length === 0) return '#';
    // Reject any scheme that is not exactly http:// or https://
    // The case-insensitive check guards against `JaVaScRiPt:` mixed-case bypass.
    const lower = trimmed.toLowerCase();
    if (lower.startsWith('http://') || lower.startsWith('https://')) {
        return trimmed;
    }
    return '#';
}


// ============================================================================
// URL split for visual hierarchy
//
// Render origin (host) distinct from path so the user can spot the source
// publisher at a glance without reading the full URL. Falls back gracefully
// if the URL is malformed.
// ============================================================================

function wsrcSplitUrl(rawUrl) {
    const str = String(rawUrl == null ? '' : rawUrl);
    // Match scheme://host(/path?...)
    const m = str.match(/^(https?:\/\/[^/?#]+)([/?#].*)?$/i);
    if (m) {
        return { origin: m[1], path: m[2] || '' };
    }
    return { origin: str, path: '' };
}


// ============================================================================
// Provider palette
//
// Each provider gets a distinct accent for its attribution chip. Hex values
// are token-mirrored in the scoped stylesheet via CSS custom properties
// (--wsrc-chip-<provider>); the JS layer chooses the modifier class and the
// CSS layer paints it. Providers absent from the table render with the
// neutral default chip class.
// ============================================================================

const PROVIDER_CHIP_CLASS = {
    gemini: 'wsrc-chip--gemini',
    google: 'wsrc-chip--gemini',
    openai: 'wsrc-chip--openai',
    anthropic: 'wsrc-chip--anthropic',
    claude: 'wsrc-chip--anthropic',
    deepseek: 'wsrc-chip--deepseek',
    xai: 'wsrc-chip--xai',
    grok: 'wsrc-chip--xai'
};

function wsrcProviderChipClass(providerName) {
    const key = String(providerName == null ? '' : providerName).toLowerCase().trim();
    return PROVIDER_CHIP_CLASS[key] || 'wsrc-chip--default';
}


// ============================================================================
// Markdown-safe transformer for the answer block
//
// Limited grammar: bold (**...**), italic (*...*), inline code (`...`),
// dash-bullet lists (lines starting with "- "), numbered lists (lines
// starting with "<digits>. "), and bracket-link `[text](url)` constructs.
// Everything else is escaped. Links validate the URL scheme via
// wsrcSafeHref. No raw HTML, no script, no iframes, no event handlers,
// no javascript:/data: URLs. The transformer is intentionally tiny: it
// does not attempt CommonMark fidelity; it covers what an LLM-synthesized
// answer block plausibly emits.
// ============================================================================

function wsrcRenderInlineMarkdown(line) {
    // Stage 1: escape the raw text. All subsequent insertions emit
    // already-escaped content via dedicated wrapper helpers, so the output
    // is safe for direct interpolation into HTML.
    let out = wsrcEscapeHtml(line);

    // Stage 2: bracket links `[text](url)`. Run BEFORE bold/italic so the
    // square-bracket text content is not consumed by emphasis matchers.
    // The pattern restricts the URL to non-paren characters so a closing
    // paren in the URL does not leak into outer markup -- a known trade-off
    // that matches common LLM output.
    out = out.replace(/\[([^\]]+)\]\(([^)]+)\)/g, function (_m, text, url) {
        const safe = wsrcSafeHref(url);
        const safeText = text; // already escaped in Stage 1
        const safeAttr = wsrcEscapeAttr(safe);
        return ''
            + '<a class="wsrc-md-link" href="' + safeAttr + '" '
            + 'target="_blank" rel="noopener noreferrer">'
            + safeText
            + '</a>';
    });

    // Stage 3: inline code spans -- backtick-delimited.
    out = out.replace(/`([^`]+)`/g, '<code class="wsrc-md-code">$1</code>');

    // Stage 4: bold (**text**). Run before italic so `**x**` doesn't get
    // first-pass-consumed by the italic pattern.
    out = out.replace(/\*\*([^*]+)\*\*/g, '<strong class="wsrc-md-bold">$1</strong>');

    // Stage 5: italic (*text*). Excludes leading/trailing whitespace so
    // mid-word asterisks (e.g., "rate 5*5") do not trigger emphasis.
    out = out.replace(/\*([^*\s][^*]*[^*\s]|\S)\*/g, '<em class="wsrc-md-italic">$1</em>');

    return out;
}

function wsrcRenderAnswerMarkdown(rawText) {
    if (rawText == null) return '';
    const text = String(rawText);
    if (text.trim() === '') return '';

    const lines = text.split('\n');
    const blocks = [];
    let currentList = null; // { kind: 'ul' | 'ol', items: [] }

    function flushList() {
        if (currentList === null) return;
        const tag = currentList.kind === 'ol' ? 'ol' : 'ul';
        const cls = currentList.kind === 'ol' ? 'wsrc-md-ol' : 'wsrc-md-ul';
        const items = currentList.items
            .map(function (item) { return '<li>' + item + '</li>'; })
            .join('');
        blocks.push('<' + tag + ' class="' + cls + '">' + items + '</' + tag + '>');
        currentList = null;
    }

    for (const rawLine of lines) {
        const line = rawLine.replace(/\s+$/, '');

        // Bullet list line
        const bulletMatch = line.match(/^\s*[-*]\s+(.+)$/);
        if (bulletMatch) {
            if (currentList === null || currentList.kind !== 'ul') {
                flushList();
                currentList = { kind: 'ul', items: [] };
            }
            currentList.items.push(wsrcRenderInlineMarkdown(bulletMatch[1]));
            continue;
        }

        // Numbered list line
        const numberedMatch = line.match(/^\s*\d+\.\s+(.+)$/);
        if (numberedMatch) {
            if (currentList === null || currentList.kind !== 'ol') {
                flushList();
                currentList = { kind: 'ol', items: [] };
            }
            currentList.items.push(wsrcRenderInlineMarkdown(numberedMatch[1]));
            continue;
        }

        // Blank line -> paragraph break
        if (line.trim() === '') {
            flushList();
            continue;
        }

        // Plain prose line -> paragraph
        flushList();
        blocks.push('<p class="wsrc-md-p">' + wsrcRenderInlineMarkdown(line) + '</p>');
    }
    flushList();

    return blocks.join('');
}


// ============================================================================
// canRender -- tolerant validation gate
//
// Parses the raw content as JSON and checks that the root is an object
// carrying the three required envelope fields (query, sources, provider).
// Returns false on any parse error or shape mismatch. Pure function: no
// side effects, no state.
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
    if (typeof parsed.query !== 'string') return false;
    if (!Array.isArray(parsed.sources)) return false;
    if (typeof parsed.provider !== 'string') return false;
    return true;
}


// ============================================================================
// Source row composition
//
// One source row carries: favicon (left, with globe glyph fallback), title
// (semibold), snippet (clamped 2-3 lines via CSS), and a small URL footer
// with origin highlighted distinctly from path. The whole row is a single
// clickable anchor to keep the click target large.
// ============================================================================

function wsrcRenderSourceRow(source) {
    const safeUrl = wsrcSafeHref(source.url);
    const escUrlAttr = wsrcEscapeAttr(safeUrl);
    const escTitle = wsrcEscapeHtml(source.title || '');
    const escSnippet = wsrcEscapeHtml(source.snippet || '');
    const split = wsrcSplitUrl(source.url);
    const escOrigin = wsrcEscapeHtml(split.origin);
    const escPath = wsrcEscapeHtml(split.path);

    const faviconHtml = (source.favicon_url && typeof source.favicon_url === 'string')
        ? '<img class="wsrc-source__favicon" '
            + 'src="' + wsrcEscapeAttr(source.favicon_url) + '" '
            + 'alt="" loading="lazy" '
            + 'onerror="this.classList.add(\'wsrc-source__favicon--broken\');">'
        : '<span class="wsrc-source__favicon-fallback" aria-hidden="true">'
            + '<i class="fa-solid fa-globe"></i></span>';

    const publishedHtml = (source.published_iso && typeof source.published_iso === 'string')
        ? '<span class="wsrc-source__published">' + wsrcEscapeHtml(source.published_iso) + '</span>'
        : '';

    return ''
        + '<a class="wsrc-source" '
        +    'href="' + escUrlAttr + '" '
        +    'target="_blank" rel="noopener noreferrer" '
        +    'aria-label="Open source: ' + escTitle + '">'
        +    '<div class="wsrc-source__icon-cell">' + faviconHtml + '</div>'
        +    '<div class="wsrc-source__body">'
        +        '<div class="wsrc-source__title">' + escTitle + '</div>'
        +        '<div class="wsrc-source__snippet">' + escSnippet + '</div>'
        +        '<div class="wsrc-source__url">'
        +            '<span class="wsrc-source__origin">' + escOrigin + '</span>'
        +            '<span class="wsrc-source__path">' + escPath + '</span>'
        +            publishedHtml
        +        '</div>'
        +    '</div>'
        +    '<div class="wsrc-source__chevron" aria-hidden="true">'
        +        '<i class="fa-solid fa-arrow-up-right-from-square"></i>'
        +    '</div>'
        + '</a>';
}


// ============================================================================
// Empty-state composition
//
// Designed empty-state for the no-results case: icon + friendly copy + the
// query text the user searched for. Visually muted but distinct from the
// host TRC's success-empty body so the two states do not collide.
// ============================================================================

function wsrcRenderEmptyState(query) {
    const escQuery = wsrcEscapeHtml(query || '');
    return ''
        + '<div class="wsrc-empty" role="status">'
        +    '<div class="wsrc-empty__glyph" aria-hidden="true">'
        +        '<i class="fa-solid fa-magnifying-glass"></i>'
        +    '</div>'
        +    '<div class="wsrc-empty__copy">'
        +        '<div class="wsrc-empty__title">No results for this query</div>'
        +        '<div class="wsrc-empty__hint">Search returned no sources for: '
        +            '<span class="wsrc-empty__query">' + escQuery + '</span>'
        +        '</div>'
        +    '</div>'
        + '</div>';
}


// ============================================================================
// Provider chip
// ============================================================================

function wsrcRenderProviderChip(provider, modelId) {
    const escProvider = wsrcEscapeHtml(provider || 'unknown');
    const chipClass = wsrcProviderChipClass(provider);
    const modelSuffix = (typeof modelId === 'string' && modelId.length > 0)
        ? '<span class="wsrc-chip__model">' + wsrcEscapeHtml(modelId) + '</span>'
        : '';
    return ''
        + '<span class="wsrc-chip ' + chipClass + '" title="Search executed via ' + wsrcEscapeAttr(provider || 'unknown') + '">'
        +    '<span class="wsrc-chip__dot" aria-hidden="true"></span>'
        +    '<span class="wsrc-chip__label">via ' + escProvider + '</span>'
        +    modelSuffix
        + '</span>';
}


// ============================================================================
// Answer block composition
// ============================================================================

function wsrcRenderAnswerBlock(answerText) {
    if (answerText == null) return '';
    const text = String(answerText);
    if (text.trim() === '') return '';
    const safeBody = wsrcRenderAnswerMarkdown(text);
    return ''
        + '<div class="wsrc-answer" role="region" aria-label="Synthesized answer">'
        +    '<div class="wsrc-answer__rail" aria-hidden="true"></div>'
        +    '<div class="wsrc-answer__body">' + safeBody + '</div>'
        + '</div>';
}


// ============================================================================
// renderHtml -- rich card composition
//
// Composition order: provider chip header band -> answer block (when present)
// -> source list (when present) OR empty state. Everything wrapped in the
// disambiguating `.web-search-result-card` root class.
// ============================================================================

function renderHtml(content) {
    let envelope;
    try {
        envelope = JSON.parse(content);
    } catch (_) {
        return '';
    }
    if (envelope === null || typeof envelope !== 'object') {
        return '';
    }

    const query = typeof envelope.query === 'string' ? envelope.query : '';
    const answer = typeof envelope.answer === 'string' ? envelope.answer : '';
    const sources = Array.isArray(envelope.sources) ? envelope.sources : [];
    const provider = typeof envelope.provider === 'string' ? envelope.provider : 'unknown';
    const modelId = typeof envelope.model_id === 'string' ? envelope.model_id : '';

    const escQuery = wsrcEscapeHtml(query);
    const providerChip = wsrcRenderProviderChip(provider, modelId);
    const answerHtml = wsrcRenderAnswerBlock(answer);

    let sourcesHtml = '';
    if (sources.length === 0 && answer.trim() === '') {
        sourcesHtml = wsrcRenderEmptyState(query);
    } else if (sources.length > 0) {
        const rows = sources.map(function (src) {
            // Defensive: each source must be an object.
            if (src === null || typeof src !== 'object') return '';
            return wsrcRenderSourceRow(src);
        }).join('');
        sourcesHtml = ''
            + '<div class="wsrc-sources" role="list" aria-label="Search sources">'
            + rows
            + '</div>';
    }

    return ''
        + '<div class="web-search-result-card wsrc-root" data-wsrc-provider="' + wsrcEscapeAttr(provider) + '">'
        +    '<div class="wsrc-header">'
        +        '<div class="wsrc-header__query-cell">'
        +            '<span class="wsrc-header__glyph" aria-hidden="true">'
        +                '<i class="fa-solid fa-magnifying-glass"></i>'
        +            '</span>'
        +            '<span class="wsrc-header__query" title="' + wsrcEscapeAttr(query) + '">'
        +                escQuery
        +            '</span>'
        +        '</div>'
        +        providerChip
        +    '</div>'
        +    answerHtml
        +    sourcesHtml
        + '</div>';
}


// ============================================================================
// Module surface
// ============================================================================

export {
    canRender,
    renderHtml,
};

if (typeof window !== 'undefined') {
    window.WebSearchResultCardRenderer = {
        canRender: canRender,
        renderHtml: renderHtml,
    };
}
