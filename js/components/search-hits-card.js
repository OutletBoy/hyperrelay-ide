// js/components/search-hits-card.js
// clickopen (chattabs CT-1, 2026-09-26): a grep or glob result in the chat is
// a list of hits, and each hit opens its file (at its line, for a grep hit)
// through OpenFileAt (open-file-at.js). A hit naming a folder shows the
// folder in the explorer.
//
// tool-result-card.js asks canRender(toolName, content) and draws
// renderHtml(toolName, content) as the card's body, the same way it hands a
// web search to web-search-result-card.js. The markup is a string because the
// card is; every value in it is escaped.
// Plan: docs/PLANS/ide-multiwindow/2026-09-23-chattabs-the-ide-feels-like-an-ide.md

// tests/test_clickopen.py keeps this covering every PATTERN / GLOB tool in
// tool-result-card.js KEY_PARAM_TABLE.
const SEARCH_TOOLS = new Set(['grep', 'grep_search', 'file_search', 'glob', 'list_dir']);

const SHOWN_FIRST = 5;      // hits in view before "Show all"
const MOST_DRAWN = 500;     // beyond this the list says how many it left out

function _esc(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function _looksLikePath(line) {
    return line.length < 400 && line === line.trim() && !/[\t<>|"*?]/.test(line)
        && !/^[[(]/.test(line) && !/\s{2,}/.test(line);
}

// grep's content mode prints "path:line:text"; its file mode and glob print
// one path a line; "no matches" and anything else stay plain text.
function parseHits(content) {
    const text = typeof content === 'string' ? content : '';
    const hits = [];
    text.split(/\r?\n/).forEach((raw) => {
        const line = raw.replace(/\s+$/, '');
        if (!line) return;
        const withLine = /^(.+?):(\d+):(.*)$/.exec(line);
        if (withLine && _looksLikePath(withLine[1])) {
            hits.push({ path: withLine[1].replace(/\\/g, '/'), line: parseInt(withLine[2], 10), text: withLine[3] });
        } else if (_looksLikePath(line) && !/^no matches$/i.test(line)) {
            hits.push({ path: line.replace(/\\/g, '/') });
        } else {
            hits.push({ note: line });
        }
    });
    return hits.some(h => h.path) ? hits : null;
}

function canRender(toolName, content) {
    return SEARCH_TOOLS.has(String(toolName || '').toLowerCase().trim()) && parseHits(content) !== null;
}

function _hitHtml(hit) {
    if (!hit.path) return '<div class="trc-hit-note" role="listitem">' + _esc(hit.note) + '</div>';
    const cut = hit.path.lastIndexOf('/');
    const dir = cut === -1 ? '' : hit.path.slice(0, cut + 1);
    const base = hit.path.slice(cut + 1);
    const lineAttr = hit.line ? ' data-open-line="' + hit.line + '"' : '';
    const where = hit.line ? ' at line ' + hit.line : '';
    return '<div role="listitem">'
        + '<button type="button" class="trc-hit" data-open-path="' + _esc(hit.path) + '"' + lineAttr
        + ' title="Open ' + _esc(hit.path + where) + '">'
        + '<span class="trc-hit__path">'
        + (dir ? '<span class="trc-hit__dir">' + _esc(dir) + '</span>' : '')
        + '<span class="trc-hit__base">' + _esc(base) + '</span>'
        + (hit.line ? '<span class="trc-hit__line">:' + hit.line + '</span>' : '')
        + '</span>'
        + (hit.text !== undefined ? '<span class="trc-hit__text">' + _esc(hit.text.trim()) + '</span>' : '')
        + '</button></div>';
}

function renderHtml(toolName, content) {
    const hits = parseHits(content) || [];
    const count = hits.filter(h => h.path).length;
    const drawn = hits.slice(0, MOST_DRAWN);
    const first = drawn.slice(0, SHOWN_FIRST).map(_hitHtml).join('');
    const rest = drawn.slice(SHOWN_FIRST).map(_hitHtml).join('');
    const left = hits.length - drawn.length;
    const more = rest
        ? '<details class="trc-hits__more"><summary>Show all ' + count + ' results</summary>'
            + '<div role="list">' + rest + '</div>'
            + (left > 0 ? '<div class="trc-hit-note">' + left + ' more not shown</div>' : '')
            + '</details>'
        : '';
    return '<div class="trc-hits mt-2" data-testid="trc-hits">'
        + '<div role="list" aria-label="' + count + (count === 1 ? ' result' : ' results') + '">' + first + '</div>'
        + more + '</div>';
}

function _onClick(event) {
    const button = event.target && event.target.closest ? event.target.closest('.trc-hit[data-open-path]') : null;
    if (!button || !window.OpenFileAt) return;
    event.preventDefault();
    const line = parseInt(button.getAttribute('data-open-line') || '', 10);
    const request = { path: button.getAttribute('data-open-path') };
    if (line > 0) { request.startLine = line; request.endLine = line; }
    window.OpenFileAt.openAt(request);
}

if (typeof window !== 'undefined' && !window.__searchHitsClickInstalled) {
    window.__searchHitsClickInstalled = true;
    document.addEventListener('click', _onClick);
}

window.SearchHitsCard = { canRender, renderHtml, parseHits };

export { canRender, renderHtml, parseHits, SEARCH_TOOLS };
