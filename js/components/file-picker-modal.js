/**
 * File Picker Modal
 * ==================
 * Reusable modal that fetches the project file tree from /api/files/list,
 * filters by extension, shows a searchable list grouped by directory,
 * and calls a callback with the selected file path.
 *
 * Usage:
 *   openFilePicker({ extensions: ['.md'], onSelect: (path) => { ... } });
 *
 * Created: 2026-03-22
 */

'use strict';

const MODAL_ID = 'hyperrelay-file-picker-modal';
const PRIORITY_DIRS = ['docs/implementation-plans'];

let _onSelectCallback = null;
let _allFiles = [];
let _filteredFiles = [];
let _extensions = [];

// ═══════════════════════════════════════════════════════════════════
// Public API
// ═══════════════════════════════════════════════════════════════════

function openFilePicker(options = {}) {
    _onSelectCallback = options.onSelect || null;
    _extensions = options.extensions || ['.md'];
    const title = options.title || 'Select a file';

    _ensureModalDOM(title);
    _showModal();
    _fetchFiles();
}

function closeFilePicker() {
    const modal = document.getElementById(MODAL_ID);
    if (modal) modal.classList.add('hidden');
    _onSelectCallback = null;
}

// ═══════════════════════════════════════════════════════════════════
// DOM
// ═══════════════════════════════════════════════════════════════════

function _ensureModalDOM(title) {
    let modal = document.getElementById(MODAL_ID);
    if (modal) {
        // Update title
        const titleEl = modal.querySelector('[data-fp-title]');
        if (titleEl) titleEl.textContent = title;
        return;
    }

    modal = document.createElement('div');
    modal.id = MODAL_ID;
    modal.className = 'fixed inset-0 z-[9999] flex items-center justify-center bg-black/60 hidden';
    modal.onclick = function (e) {
        if (e.target === modal) closeFilePicker();
    };

    modal.innerHTML = `
        <div class="bg-[#1a1a1d] border border-[#3f3f46] rounded-lg shadow-2xl w-[420px] max-h-[70vh] flex flex-col overflow-hidden">
            <!-- Header -->
            <div class="flex items-center justify-between px-4 py-2.5 border-b border-[#27272a]">
                <span data-fp-title class="text-sm font-semibold text-gray-200">
                    <i class="fa-solid fa-folder-open text-cyan-400 mr-1.5"></i>${_escHtml(title)}
                </span>
                <button onclick="window.closeFilePicker()" class="text-gray-500 hover:text-gray-300 text-xs">
                    <i class="fa-solid fa-times"></i>
                </button>
            </div>
            <!-- Search -->
            <div class="px-3 py-2 border-b border-[#27272a]">
                <input id="fp-search-input" type="text" placeholder="Search files..."
                    class="w-full bg-[#0d0d0f] border border-[#3f3f46] rounded px-2.5 py-1.5 text-xs text-gray-300 placeholder-gray-600 focus:outline-none focus:border-cyan-500"
                    oninput="window._fpFilterFiles(this.value)">
            </div>
            <!-- File list -->
            <div id="fp-file-list" class="flex-1 overflow-y-auto px-1 py-1" style="max-height: 50vh;">
                <div class="text-center py-6 text-gray-500 text-xs">
                    <i class="fa-solid fa-spinner fa-spin text-cyan-400"></i>
                    <span class="ml-1">Loading files...</span>
                </div>
            </div>
            <!-- Footer -->
            <div class="px-3 py-1.5 border-t border-[#27272a] text-[10px] text-gray-600 text-center">
                Click a file to select · Esc to cancel
            </div>
        </div>`;

    document.body.appendChild(modal);

    // Escape key handler
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') closeFilePicker();
    });
}

function _showModal() {
    const modal = document.getElementById(MODAL_ID);
    if (!modal) return;
    modal.classList.remove('hidden');
    // Focus search input
    setTimeout(function () {
        const input = document.getElementById('fp-search-input');
        if (input) { input.value = ''; input.focus(); }
    }, 50);
}

// ═══════════════════════════════════════════════════════════════════
// Data Fetching
// ═══════════════════════════════════════════════════════════════════

async function _fetchFiles() {
    try {
        const resp = await fetch('/api/files/list');
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        const allFiles = await resp.json();

        // Filter by extensions
        _allFiles = allFiles.filter(function (f) {
            if (f.endsWith('/')) return false; // skip directories
            for (var i = 0; i < _extensions.length; i++) {
                if (f.toLowerCase().endsWith(_extensions[i])) return true;
            }
            return false;
        });

        // Sort: priority dirs first, then alphabetical
        _allFiles.sort(function (a, b) {
            var aPri = _isPriorityDir(a) ? 0 : 1;
            var bPri = _isPriorityDir(b) ? 0 : 1;
            if (aPri !== bPri) return aPri - bPri;
            return a.localeCompare(b);
        });

        _filteredFiles = _allFiles;
        _renderFileList();
    } catch (e) {
        console.error('[FilePicker] Fetch error:', e);
        var list = document.getElementById('fp-file-list');
        if (list) list.innerHTML = '<div class="text-center py-6 text-red-400 text-xs">Failed to load file list</div>';
    }
}

function _isPriorityDir(filePath) {
    for (var i = 0; i < PRIORITY_DIRS.length; i++) {
        if (filePath.startsWith(PRIORITY_DIRS[i])) return true;
    }
    return false;
}

// ═══════════════════════════════════════════════════════════════════
// Filtering & Rendering
// ═══════════════════════════════════════════════════════════════════

function _fpFilterFiles(query) {
    var q = (query || '').toLowerCase().trim();
    if (!q) {
        _filteredFiles = _allFiles;
    } else {
        _filteredFiles = _allFiles.filter(function (f) {
            return f.toLowerCase().indexOf(q) !== -1;
        });
    }
    _renderFileList();
}

function _renderFileList() {
    var list = document.getElementById('fp-file-list');
    if (!list) return;

    if (_filteredFiles.length === 0) {
        list.innerHTML = '<div class="text-center py-6 text-gray-500 text-xs">'
            + '<i class="fa-solid fa-file-circle-xmark text-xl text-gray-600/50 mb-2"></i>'
            + '<p>No matching files found</p></div>';
        return;
    }

    // Group by directory
    var groups = {};
    for (var i = 0; i < _filteredFiles.length; i++) {
        var f = _filteredFiles[i];
        var lastSlash = f.lastIndexOf('/');
        var dir = lastSlash >= 0 ? f.substring(0, lastSlash) : '(root)';
        var name = lastSlash >= 0 ? f.substring(lastSlash + 1) : f;
        if (!groups[dir]) groups[dir] = [];
        groups[dir].push({ path: f, name: name });
    }

    var html = '';
    var dirs = Object.keys(groups);
    for (var d = 0; d < dirs.length; d++) {
        var dirName = dirs[d];
        var files = groups[dirName];
        var isPriority = _isPriorityDir(dirName + '/');
        var dirIcon = isPriority ? 'fa-star text-amber-400' : 'fa-folder text-cyan-500/60';

        html += '<div class="mb-1">';
        html += '<div class="px-2 py-0.5 text-[10px] text-gray-500 font-semibold uppercase flex items-center gap-1">'
            + '<i class="fa-solid ' + dirIcon + ' text-[9px]"></i>'
            + _escHtml(dirName)
            + '<span class="text-gray-700 font-normal">(' + files.length + ')</span>'
            + '</div>';

        for (var fi = 0; fi < files.length; fi++) {
            var file = files[fi];
            html += '<button onclick="window._fpSelectFile(\'' + _escAttr(file.path) + '\')" '
                + 'class="w-full text-left px-3 py-1.5 rounded text-xs text-gray-300 hover:bg-cyan-500/10 hover:text-cyan-300 transition-colors flex items-center gap-2">'
                + '<i class="fa-solid fa-file-lines text-[10px] text-gray-600"></i>'
                + '<span class="truncate">' + _escHtml(file.name) + '</span>'
                + '</button>';
        }

        html += '</div>';
    }

    list.innerHTML = html;
}

// ═══════════════════════════════════════════════════════════════════
// Selection
// ═══════════════════════════════════════════════════════════════════

function _fpSelectFile(filePath) {
    closeFilePicker();
    if (_onSelectCallback) {
        _onSelectCallback(filePath);
    }
}

// ═══════════════════════════════════════════════════════════════════
// Escaping
// ═══════════════════════════════════════════════════════════════════

function _escHtml(s) {
    if (!s) return '';
    var d = document.createElement('div');
    d.textContent = s;
    return d.innerHTML;
}

function _escAttr(s) {
    if (!s) return '';
    return String(s).replace(/\\/g, '\\\\').replace(/'/g, "\\'").replace(/"/g, '&quot;');
}

// ═══════════════════════════════════════════════════════════════════
// Window Exposures
// ═══════════════════════════════════════════════════════════════════

window.openFilePicker = openFilePicker;
window.closeFilePicker = closeFilePicker;
window._fpFilterFiles = _fpFilterFiles;
window._fpSelectFile = _fpSelectFile;

export { openFilePicker, closeFilePicker };
