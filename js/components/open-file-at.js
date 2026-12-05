// js/components/open-file-at.js
// clickopen (chattabs CT-1, 2026-09-26): a file named in the chat opens the
// way an IDE opens it.
//   * a Read opens at the lines it read, highlighted, and the explorer shows
//     and chooses the file;
//   * an Edit or Write opens as a diff of that change; "Open file" on the
//     notice shows the file itself with the changed lines highlighted;
//   * a search hit opens at its line (search-hits-card.js), and a file:line
//     in the AI's own text is a link (js/ui/file-references.js).
// Every chat surface calls ONE entry point, openAt(request). Opens run one at
// a time and the newest click wins: a click overtaken while it waits is
// dropped, so a slow file can never land on top of the one asked for last.
// Plan: docs/PLANS/ide-multiwindow/2026-09-23-chattabs-the-ide-feels-like-an-ide.md

// ================================================================
// WHICH TOOL CARDS OPEN HOW
// tests/test_clickopen.py keeps these two sets covering every tool the
// card shows a PATH for (tool-result-card.js KEY_PARAM_TABLE) and every name
// the card draws a diff for (its isFileEditOrWrite list).
// ================================================================
const READ_TOOLS = new Set(['file_read', 'read_file', 'read']);
const CHANGE_TOOLS = new Set([
    'file_edit', 'edit_file', 'edit', 'file_write', 'write_file', 'write',
    'create_file', 'patch_file',
]);

let _ticket = 0;                 // the newest request's number
let _pending = 0;                // requests not yet finished
let _queue = Promise.resolve();  // opens run one after another
let _mark = null;                // { model, ids } of the current highlight
const _watched = new WeakSet();  // editors whose cursor clears the highlight

function _say(text, kind) {
    if (typeof window.showToast === 'function') window.showToast(text, kind || 'info');
}

function _base(path) {
    return String(path).split('/').pop();
}

function _slashes(path) {
    return String(path == null ? '' : path).trim().replace(/\\/g, '/').replace(/^\.\//, '');
}

// ================================================================
// WHERE THE FILE IS
// ================================================================

// A path the AI gave in full becomes the project-relative path the explorer
// and the file routes use. Windows drive paths compare without case.
async function _projectPath(raw) {
    const path = _slashes(raw);
    const drive = /^[A-Za-z]:\//.test(path);
    if (!drive && path.charAt(0) !== '/') return path;
    const response = await fetch('/api/files/root', { cache: 'no-store' });
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const info = await response.json();
    const root = _slashes(info.root).replace(/\/+$/, '');
    const rootIsDrive = /^[A-Za-z]:\//.test(root);
    // "/src/app.py" under a Windows project means the project's own src
    if (!drive && rootIsDrive) return path.replace(/^\/+/, '');
    const a = rootIsDrive ? path.toLowerCase() : path;
    const b = rootIsDrive ? root.toLowerCase() : root;
    if (a.indexOf(b + '/') === 0) return path.slice(root.length + 1);
    return path;   // outside the project: the server's path wall answers
}

// 'file' | 'missing' | 'outside' -- the route's own verdict, never a guess.
async function _stat(path) {
    const response = await fetch('/api/files/meta?path=' + encodeURIComponent(path) + '&t=' + Date.now(),
        { cache: 'no-store' });
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const data = await response.json();
    const meta = (data && Array.isArray(data.files) && data.files[0]) || {};
    if (meta.error === 'access_denied') return 'outside';
    return meta.exists ? 'file' : 'missing';
}

function _treeRows(kind) {
    return Array.from(document.querySelectorAll('#file-tree [data-path][data-kind="' + kind + '"]'))
        .map(row => row.getAttribute('data-path'));
}

// A bare name ("util.js") or a partial path the AI wrote: the project files
// that end with it, shallowest first, then by name.
function _filesNamed(path) {
    const want = path.replace(/^\/+/, '').toLowerCase();
    if (!want) return [];
    const known = new Set(_treeRows('file'));
    (Array.isArray(window.projectFiles) ? window.projectFiles : []).forEach(p => known.add(_slashes(p)));
    return Array.from(known)
        .filter(p => p.toLowerCase() === want || p.toLowerCase().endsWith('/' + want))
        .sort((x, y) => (x.split('/').length - y.split('/').length) || x.localeCompare(y));
}

// ================================================================
// THE EDITOR
// ================================================================

// The editor pane's diff view (editor-pane.js makes one, in #monaco-diff-container).
function _diffEditor() {
    const box = document.getElementById('monaco-diff-container');
    const all = (window.monaco && typeof monaco.editor.getDiffEditors === 'function')
        ? monaco.editor.getDiffEditors() : [];
    return all.find(d => box && box.contains(d.getContainerDomNode())) || null;
}

// The editor that shows `path` right now: the code editor with its model,
// the right side of a diff, or none (an image, a binary file, a large file
// the phone is still asking about).
function _editorFor(path) {
    if (window.isDiffViewActive) {
        const diff = _diffEditor();
        return diff ? diff.getModifiedEditor() : null;
    }
    const editor = window.editorInstance;
    const entry = typeof window.getOpenMonacoEntry === 'function' ? window.getOpenMonacoEntry(path) : null;
    return (editor && entry && entry.model && editor.getModel() === entry.model) ? editor : null;
}

function _clearMark() {
    if (_mark && !_mark.model.isDisposed()) _mark.model.deltaDecorations(_mark.ids, []);
    _mark = null;
}

// The highlight stays until the person moves the cursor themselves.
function _watch(editor) {
    if (_watched.has(editor)) return;
    _watched.add(editor);
    editor.onDidChangeCursorSelection((event) => {
        if (event.source === 'mouse' || event.source === 'keyboard') _clearMark();
    });
}

// The last line with text: a file that ends in a newline has an empty line
// after it that no tool counts.
function _lastLine(model) {
    const count = model.getLineCount();
    return (count > 1 && model.getLineLength(count) === 0) ? count - 1 : count;
}

function _range(start, end) {
    const span = end && end !== start ? start + '-' + end : String(start);
    return (end && end !== start ? 'Lines ' : 'Line ') + span;
}

// Selects and marks lines start..end (end null: to the end). Lines the file
// no longer has are said out loud, and the nearest real lines are shown.
function _highlight(editor, name, startLine, endLine) {
    const model = editor.getModel();
    const last = _lastLine(model);
    let start = Math.max(1, startLine);
    let end = endLine ? Math.max(start, endLine) : last;
    let note = '';
    if (start > last) {
        note = _range(startLine, endLine) + (endLine && endLine !== startLine ? ' are' : ' is')
            + ' past the end of ' + name + ' now (it has ' + last + (last === 1 ? ' line' : ' lines')
            + '). Showing the end.';
        start = end = last;
    } else if (end > last) {
        if (endLine) note = name + ' is shorter now; showing lines ' + start + '-' + last + '.';
        end = last;
    }
    const range = new monaco.Range(start, 1, end, model.getLineMaxColumn(end));
    editor.setSelection(range);
    editor.revealLinesInCenter(start, end);
    _clearMark();
    _mark = {
        model,
        ids: model.deltaDecorations([], [{
            range: new monaco.Range(start, 1, end, 1),
            options: {
                isWholeLine: true,
                className: 'hr-open-range',
                linesDecorationsClassName: 'hr-open-range-gutter',
                overviewRuler: { color: 'rgba(96, 165, 250, 0.7)', position: monaco.editor.OverviewRulerLane.Full },
            },
        }]),
    };
    _watch(editor);
    return { startLine: start, endLine: end, note };
}

// ================================================================
// A CHANGE, AS A DIFF
// ================================================================

// The FileDiff envelope file_edit / file_write return (see
// server/engine_rebuild/tools/file_diff.py) as hunks of old and new lines.
function _hunks(lines) {
    const hunks = [];
    let hunk = null;
    const fresh = (line) => ({
        oldStart: line.old_lineno || 0, oldCount: -1,
        newStart: line.new_lineno || 0, newCount: -1, old: [], neu: [],
    });
    lines.forEach((line) => {
        if (!line || typeof line !== 'object') return;
        if (line.kind === 'hunk_header') {
            const m = /@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/.exec(line.text || '');
            hunk = m ? {
                oldStart: +m[1], oldCount: m[2] === undefined ? 1 : +m[2],
                newStart: +m[3], newCount: m[4] === undefined ? 1 : +m[4], old: [], neu: [],
            } : fresh(line);
            hunks.push(hunk);
            return;
        }
        if (!hunk) { hunk = fresh(line); hunks.push(hunk); }
        const text = String(line.text == null ? '' : line.text);
        if (line.kind === 'context') { hunk.old.push(text); hunk.neu.push(text); }
        else if (line.kind === 'deletion') hunk.old.push(text);
        else if (line.kind === 'addition') hunk.neu.push(text);
    });
    return hunks;
}

// Where a hunk's lines begin, as an array index. A hunk with no lines on a
// side names the line BEFORE it (unified-diff convention).
function _at(start, count) {
    return count === 0 ? start : Math.max(0, start - 1);
}

function _matches(file, index, lines) {
    for (let i = 0; i < lines.length; i++) {
        if (file[index + i] !== lines[i]) return false;
    }
    return index + lines.length <= file.length;
}

function _swap(file, hunks, fromSide, toSide) {
    let out = file;
    hunks.slice().reverse().forEach((h) => {
        const index = fromSide === 'neu' ? _at(h.newStart, h.newCount) : _at(h.oldStart, h.oldCount);
        out = out.slice(0, index).concat(h[toSide], out.slice(index + h[fromSide].length));
    });
    return out;
}

// Before / after for the diff, measured against the file as it is NOW:
// 'applied' (the file still has the change), 'reverted' (it has what was
// there before), or 'changed' (neither: the edit is shown on its own).
function rebuildChange(now, diff) {
    const file = String(now == null ? '' : now).replace(/\r\n/g, '\n').split('\n');
    const hunks = _hunks(Array.isArray(diff && diff.lines) ? diff.lines : []);
    const added = (diff.lines || []).filter(l => l && l.kind === 'addition' && l.new_lineno)
        .map(l => l.new_lineno);
    const first = added.length ? Math.min.apply(null, added) : ((hunks[0] && hunks[0].newStart) || 1);
    const last = added.length ? Math.max.apply(null, added) : first;
    const joined = file.join('\n');
    if (!hunks.length) return { state: 'applied', before: joined, after: joined, first, last };
    if (hunks.every(h => _matches(file, _at(h.newStart, h.newCount), h.neu))) {
        return { state: 'applied', before: _swap(file, hunks, 'neu', 'old').join('\n'), after: joined, first, last };
    }
    if (hunks.every(h => _matches(file, _at(h.oldStart, h.oldCount), h.old))) {
        return { state: 'reverted', before: joined, after: _swap(file, hunks, 'old', 'neu').join('\n'), first, last };
    }
    return {
        state: 'changed',
        before: hunks.map(h => h.old.join('\n')).join('\n...\n'),
        after: hunks.map(h => h.neu.join('\n')).join('\n...\n'),
        first: 1, last: 1,
    };
}

const CHANGE_NOTES = {
    applied: 'Showing the change from this edit.',
    reverted: 'This change was reverted; the file no longer has it. Showing what the edit did.',
    changed: 'This file has changed since this edit. Showing the edit on its own.',
};

async function _showChange(path, diff) {
    const staged = window.StagingManager && typeof window.StagingManager.getFileInfo === 'function'
        && window.StagingManager.getFileInfo(path);
    if (staged && staged.sessionId && window.isDiffViewActive) {
        _notice(path, 'This change is waiting for your approval.');
        return { view: 'diff', state: 'staged' };
    }
    const editor = _editorFor(path);
    if (!editor) return { view: 'file' };
    const response = await fetch('/api/files/read?path=' + encodeURIComponent(path) + '&t=' + Date.now());
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const data = await response.json();
    const change = rebuildChange(data.content || '', diff);
    const lang = editor.getModel().getLanguageId();
    window.showDiffView(path, change.before, change.after, lang);
    const shown = _diffEditor();
    if (shown) shown.getModifiedEditor().revealLineInCenter(Math.max(1, change.first));
    _notice(path, CHANGE_NOTES[change.state], {
        label: 'Open file',
        run: () => _openFileItself(path, change.state === 'applied' ? change : null),
    });
    return { view: 'diff', state: change.state };
}

// "Open file" on a diff: the file itself, the changed lines marked.
function _openFileItself(path, change) {
    if (typeof window.exitDiffView === 'function') window.exitDiffView();
    _hideNotice();
    const editor = _editorFor(path);
    if (editor && change) _highlight(editor, _base(path), change.first, change.last);
}

// ================================================================
// THE NOTICE ABOVE THE EDITOR
// ================================================================
let _noticePath = '';

function _el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
}

function _noticeEl() {
    let bar = document.getElementById('hr-open-notice');
    if (bar) return bar;
    const crumbs = document.querySelector('.editor-pane .editor-breadcrumbs');
    if (!crumbs) return null;
    bar = _el('div', 'hr-open-notice');
    bar.id = 'hr-open-notice';
    bar.setAttribute('role', 'status');
    bar.setAttribute('aria-live', 'polite');
    bar.hidden = true;
    const icon = _el('i', 'fa-solid fa-circle-info hr-open-notice__icon');
    icon.setAttribute('aria-hidden', 'true');
    const action = _el('button', 'hr-open-notice__action');
    action.type = 'button';
    action.setAttribute('data-open-notice-action', 'open-file');
    const close = _el('button', 'hr-open-notice__close');
    close.type = 'button';
    close.setAttribute('aria-label', 'Dismiss this note');
    close.appendChild(_el('i', 'ri-close-line'));
    close.addEventListener('click', _hideNotice);
    bar.append(icon, _el('span', 'hr-open-notice__text'), action, close);
    crumbs.insertAdjacentElement('afterend', bar);
    return bar;
}

function _notice(path, text, action) {
    const bar = _noticeEl();
    if (!bar || !text) return;
    _noticePath = path;
    bar.querySelector('.hr-open-notice__text').textContent = text;
    const button = bar.querySelector('.hr-open-notice__action');
    button.hidden = !action;
    button.textContent = action ? action.label : '';
    button.onclick = action ? action.run : null;
    bar.hidden = false;
}

function _hideNotice() {
    const bar = document.getElementById('hr-open-notice');
    if (bar) bar.hidden = true;
    _noticePath = '';
}

document.addEventListener('hr:activeFileChanged', (event) => {
    const path = event && event.detail && event.detail.path;
    if (_noticePath && path !== _noticePath) _hideNotice();
});

// ================================================================
// OPENING
// ================================================================

async function _reveal(path) {
    if (typeof window.revealInExplorer === 'function') await window.revealInExplorer(path);
}

function _offline(path) {
    _say('Could not reach the IDE to open ' + (_base(path) || 'the file')
        + '. Check the connection and try again.', 'error');
    return { ok: false, reason: 'offline', path };
}

async function _open(request, ticket) {
    const overtaken = () => ticket !== _ticket;
    const dropped = { ok: false, reason: 'overtaken' };
    _hideNotice();
    let path;
    let kind;
    try {
        path = await _projectPath(request.path);
        if (!path) return { ok: false, reason: 'empty' };
        kind = await _stat(path);
    } catch (e) {
        return _offline(path || _slashes(request.path));
    }
    if (overtaken()) return dropped;
    if (kind === 'missing' && _treeRows('folder').indexOf(path) !== -1) {
        await _reveal(path);
        if (window.PhoneShell && window.PhoneShell.isPhone()) window.PhoneShell.show('files');
        return { ok: true, path, view: 'folder' };
    }
    if (kind === 'missing' && path.charAt(0) !== '/' && !/^[A-Za-z]:\//.test(path)) {
        const named = _filesNamed(path);
        if (named.length > 1) {
            _say(named.length + ' files are named ' + path + '; opening ' + named[0] + '.', 'info');
        }
        if (named.length) { path = named[0]; kind = 'file'; }
    }
    if (kind === 'outside') {
        _say('Access denied: ' + path + ' is outside this project, so it can\'t be opened here.', 'error');
        return { ok: false, reason: 'outside', path };
    }
    if (kind === 'missing') {
        _say('This file is no longer at ' + path + '. It may have been moved or deleted.', 'warning');
        return { ok: false, reason: 'missing', path };
    }
    _clearMark();
    let opened = false;
    try { opened = await window.openFileInEditor(path); } catch (e) { opened = false; }
    if (overtaken()) return dropped;
    if (!opened) return { ok: false, reason: 'failed', path };
    await _reveal(path);
    if (overtaken()) return dropped;
    const result = { ok: true, path, view: 'file' };
    if (request.mode === 'diff' && request.diff) {
        try { Object.assign(result, await _showChange(path, request.diff)); }
        catch (e) { console.warn('[clickopen] the diff could not be built; showing the file', e); }
        return result;
    }
    const editor = request.startLine ? _editorFor(path) : null;
    if (editor) {
        const shown = _highlight(editor, _base(path), request.startLine, request.endLine);
        result.startLine = shown.startLine;
        result.endLine = shown.endLine;
        if (shown.note) _notice(path, shown.note);
    }
    return result;
}

/**
 * Open a file from the chat. request = {
 *   path,                 as the AI or the tool gave it (relative or full)
 *   startLine, endLine,   1-based; endLine null with a startLine = to the end
 *   mode: 'diff', diff    a FileDiff envelope's `diff` for an Edit / Write
 * } -> Promise<{ ok, path, reason?, view?, state?, startLine?, endLine? }>
 */
function openAt(request) {
    const ticket = ++_ticket;
    _pending += 1;
    const run = _queue.then(() => (ticket === _ticket
        ? _open(request || {}, ticket)
        : { ok: false, reason: 'overtaken' }));
    _queue = run.catch(() => {});
    return run.catch((e) => {
        console.warn('[clickopen] open failed', e);
        return { ok: false, reason: 'failed' };
    }).finally(() => { _pending -= 1; });
}

// ================================================================
// FROM A TOOL CARD
// ================================================================

// file_read's offset is the 1-based line it starts at (0 or missing = line 1)
// and its limit a count; other tools give 1-based start_line / end_line.
function readRange(input) {
    if (!input || typeof input !== 'object') return null;
    const int = (v) => (typeof v === 'number' && isFinite(v)) ? Math.floor(v)
        : ((typeof v === 'string' && /^\d+$/.test(v)) ? parseInt(v, 10) : null);
    const s1 = int(input.start_line);
    const e1 = int(input.end_line);
    if (s1 !== null && s1 >= 1) return { startLine: s1, endLine: (e1 !== null && e1 >= s1) ? e1 : null };
    const offset = int(input.offset);
    const limit = int(input.limit);
    if (offset === null && limit === null) return null;
    const start = (offset !== null && offset >= 1) ? offset : 1;
    return { startLine: start, endLine: (limit !== null && limit >= 1) ? start + limit - 1 : null };
}

function _text(content) {
    if (typeof content === 'string') return content;
    if (Array.isArray(content)) return content.map(p => (p && typeof p.text === 'string') ? p.text : '').join('');
    return '';
}

function diffFrom(content) {
    try {
        const envelope = JSON.parse(_text(content));
        const diff = envelope && envelope.diff;
        return (diff && typeof diff === 'object' && Array.isArray(diff.lines)) ? diff : null;
    } catch (e) {
        return null;
    }
}

// A path chip in a tool card (tool-result-card.js, file-diff-card.js).
function openFromChip(chip, path) {
    const card = chip && chip.closest ? chip.closest('.tool-result-card') : null;
    const name = String((card && (card.__trcToolName || card.getAttribute('data-tool-name'))) || '')
        .toLowerCase().trim();
    const input = card ? card.__trcToolInput : null;
    const target = path || (input && input.path) || '';
    if (CHANGE_TOOLS.has(name)) {
        const diff = diffFrom(card.__trcContent);
        return openAt(diff ? { path: target, mode: 'diff', diff } : { path: target });
    }
    if (READ_TOOLS.has(name)) {
        const range = readRange(input);
        return openAt(range ? { path: target, startLine: range.startLine, endLine: range.endLine } : { path: target });
    }
    return openAt({ path: target });
}

window.OpenFileAt = {
    openAt,
    openFromChip,
    readRange,
    rebuildChange,
    busy: () => _pending > 0,
};

export { openAt, openFromChip, readRange, rebuildChange, diffFrom, READ_TOOLS, CHANGE_TOOLS };
