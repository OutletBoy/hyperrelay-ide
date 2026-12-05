// js/components/settings-tabs/skills-store.js
// T6.3b: Skill Store — browse, search, pagination, detail modal
// Extracted from index.html (Feature C: Unified Skill Store)

function _storeSkeletonHtml() {
    let html = '';
    for (let i = 0; i < 6; i++) {
        html += '<div class="bg-slate-800/50 border border-blue-600/10 rounded-lg p-3 animate-pulse">'
            + '<div class="flex items-center gap-2 mb-2"><div class="w-5 h-5 bg-slate-700 rounded"></div><div class="h-4 bg-slate-700 rounded w-32"></div></div>'
            + '<div class="h-3 bg-slate-700/60 rounded w-full mb-1.5"></div>'
            + '<div class="h-3 bg-slate-700/40 rounded w-2/3"></div>'
            + '</div>';
    }
    return html;
}

function _renderStoreCard(s) {
    var _esc = function (str) { return (str || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); };
    var safeId = (s.id || '').replace(/'/g, "\\'");
    var safeName = _esc(s.name || s.id || '');
    var safeSlug = _esc(s.id || '');
    var safeDesc = _esc(s.description || '');
    var safeAuthor = _esc(s.author || '');
    var safeVersion = _esc(s.version || 'latest');
    var tagChips = (s.tags || []).slice(0, 3).map(function (t) {
        return '<span class="text-[8px] bg-blue-900/40 text-blue-300/80 px-1.5 py-0.5 rounded">' + _esc(t) + '</span>';
    }).join(' ');

    var displayName = safeName;

    return '<div class="bg-slate-800/50 border border-blue-600/10 rounded-lg p-3 hover:border-blue-500/30 hover:bg-slate-800/70 transition-all group">'
        + '<div class="cursor-pointer" onclick="_showSkillDetail(\'' + safeId + '\')">'
        + '<div class="flex items-center gap-2 mb-1.5">'
        + '<i class="fa-solid fa-puzzle-piece text-blue-400 text-xs flex-shrink-0"></i>'
        + '<span class="text-sm font-medium text-blue-200 truncate">' + displayName + '</span>'
        + (safeVersion !== 'latest' ? '<span class="text-[8px] text-gray-600 flex-shrink-0">v' + safeVersion + '</span>' : '')
        + '</div>'
        + (safeSlug !== displayName ? '<p class="text-[9px] text-gray-600 mb-1 ml-5 font-mono truncate">' + safeSlug + '</p>' : '')
        + (safeDesc
            ? '<p class="text-[11px] text-gray-400 mb-2 ml-5 line-clamp-2 leading-relaxed">' + safeDesc + '</p>'
            : '<p class="text-[11px] text-gray-600 italic mb-2 ml-5">No description available</p>')
        + '<div class="flex items-center gap-2 flex-wrap ml-5">'
        + (safeAuthor ? '<span class="text-[9px] text-gray-500"><i class="fa-solid fa-user text-[7px] mr-0.5"></i>' + safeAuthor + '</span>' : '')
        + tagChips
        + '</div>'
        + '</div>'
        + '<div class="flex items-center justify-between mt-2.5 pt-2 border-t border-slate-700/30">'
        + '<button onclick="event.stopPropagation(); _showSkillDetail(\'' + safeId + '\')" '
        + 'class="text-[10px] text-blue-400/70 hover:text-blue-300 transition-colors flex items-center gap-1">'
        + '<i class="fa-solid fa-eye text-[8px]"></i> View Details</button>'
        + '<button onclick="event.stopPropagation(); _previewAndDownload(\'' + safeId + '\')" '
        + 'class="bg-cyan-600/80 hover:bg-cyan-500 text-white px-2.5 py-1.5 rounded-md text-[10px] flex items-center gap-1 whitespace-nowrap opacity-80 group-hover:opacity-100 transition-opacity">'
        + '<i class="fa-solid fa-download text-[9px]"></i> Install</button>'
        + '</div>'
        + '</div>';
}

function _renderStorePagination(page, total, pageSize) {
    const paginationEl = document.getElementById('skill-store-pagination');
    if (!paginationEl) return;
    const totalPages = Math.ceil(total / pageSize);
    if (totalPages <= 1) { paginationEl.innerHTML = '<span class="text-gray-600">' + total + ' skills</span>'; return; }

    const start = (page - 1) * pageSize + 1;
    const end = Math.min(page * pageSize, total);

    let pagesHtml = '';
    const maxButtons = 5;
    let startPage = Math.max(1, page - Math.floor(maxButtons / 2));
    let endPage = Math.min(totalPages, startPage + maxButtons - 1);
    if (endPage - startPage < maxButtons - 1) startPage = Math.max(1, endPage - maxButtons + 1);

    if (startPage > 1) pagesHtml += '<button onclick="_goToStorePage(1)" class="px-2 py-1 rounded text-gray-400 hover:text-blue-300 hover:bg-slate-700/50">1</button>';
    if (startPage > 2) pagesHtml += '<span class="text-gray-600 px-1">...</span>';

    for (let p = startPage; p <= endPage; p++) {
        const isActive = p === page;
        pagesHtml += '<button onclick="_goToStorePage(' + p + ')" class="px-2 py-1 rounded ' + (isActive ? 'bg-blue-600/40 text-blue-300 font-medium' : 'text-gray-400 hover:text-blue-300 hover:bg-slate-700/50') + '">' + p + '</button>';
    }

    if (endPage < totalPages - 1) pagesHtml += '<span class="text-gray-600 px-1">...</span>';
    if (endPage < totalPages) pagesHtml += '<button onclick="_goToStorePage(' + totalPages + ')" class="px-2 py-1 rounded text-gray-400 hover:text-blue-300 hover:bg-slate-700/50">' + totalPages + '</button>';

    paginationEl.innerHTML = '<span class="text-gray-600">' + start + '\u2013' + end + ' of ' + total + '</span>'
        + '<div class="flex items-center gap-0.5">'
        + (page > 1 ? '<button onclick="_goToStorePage(' + (page - 1) + ')" class="px-2 py-1 rounded text-gray-400 hover:text-blue-300 hover:bg-slate-700/50"><i class="fa-solid fa-chevron-left text-[9px]"></i></button>' : '')
        + pagesHtml
        + (page < totalPages ? '<button onclick="_goToStorePage(' + (page + 1) + ')" class="px-2 py-1 rounded text-gray-400 hover:text-blue-300 hover:bg-slate-700/50"><i class="fa-solid fa-chevron-right text-[9px]"></i></button>' : '')
        + '</div>';
}

async function _loadSkillStore(page) {
    const results = document.getElementById('skill-store-results');
    if (!results) return;
    window._skillsStorePage = page || 1;

    results.innerHTML = _storeSkeletonHtml();

    const q = window._skillsStoreQuery.trim();
    const params = new URLSearchParams({ page: window._skillsStorePage, page_size: window._STORE_PAGE_SIZE });
    if (q) params.set('q', q);

    const endpoint = q
        ? '/api/skills/registry/search?' + params.toString()
        : '/api/skills/registry/browse?' + params.toString();

    try {
        const resp = await fetch(endpoint);
        const data = await resp.json();

        if (!data.ok) {
            results.innerHTML = '<div class="text-center py-6"><i class="fa-solid fa-circle-exclamation text-red-400 text-xl mb-2 block"></i>'
                + '<p class="text-xs text-red-400">' + (data.error || 'Failed to load skills') + '</p>'
                + '<button onclick="_loadSkillStore(' + window._skillsStorePage + ')" class="text-[10px] text-blue-400 hover:text-blue-300 mt-2">Retry</button></div>';
            return;
        }

        window._skillsStoreLoaded = true;
        window._skillsStoreTotal = data.total || 0;
        window._skillsStoreData = data.skills || [];

        if (window._skillsStoreData.length === 0) {
            results.innerHTML = '<div class="text-center py-6"><i class="fa-solid fa-search text-gray-600 text-xl mb-2 block"></i>'
                + '<p class="text-xs text-gray-500">' + (q ? 'No skills match "' + q.replace(/</g, '&lt;') + '"' : 'No skills available') + '</p>'
                + (q ? '<button onclick="_clearStoreSearch()" class="text-[10px] text-blue-400 hover:text-blue-300 mt-2">Clear search</button>' : '') + '</div>';
            _renderStorePagination(window._skillsStorePage, 0, window._STORE_PAGE_SIZE);
            return;
        }

        results.innerHTML = window._skillsStoreData.map(s => _renderStoreCard(s)).join('');
        _renderStorePagination(window._skillsStorePage, window._skillsStoreTotal, window._STORE_PAGE_SIZE);

    } catch (e) {
        results.innerHTML = '<div class="text-center py-6"><i class="fa-solid fa-wifi text-red-400/60 text-xl mb-2 block"></i>'
            + '<p class="text-xs text-red-400">Connection error: ' + e.message + '</p>'
            + '<button onclick="_loadSkillStore(' + window._skillsStorePage + ')" class="text-[10px] text-blue-400 hover:text-blue-300 mt-2">Retry</button></div>';
    }
}

function _onStoreSearchInput(value) {
    if (window._skillsStoreDebounce) clearTimeout(window._skillsStoreDebounce);
    window._skillsStoreDebounce = setTimeout(function () {
        window._skillsStoreQuery = value;
        window._skillsStorePage = 1;
        _loadSkillStore(1);
    }, 300);
}

function _clearStoreSearch() {
    window._skillsStoreQuery = '';
    window._skillsStorePage = 1;
    const input = document.getElementById('skill-store-search');
    if (input) input.value = '';
    _loadSkillStore(1);
}

function _goToStorePage(page) {
    window._skillsStorePage = page;
    _loadSkillStore(page);
    const el = document.getElementById('skill-store-content');
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

async function _previewAndDownload(skillId) {
    const done = await window.SettingsDialog.confirm({
        title: 'Download the "' + skillId + '" skill?',
        message: 'It goes to Quarantine first and is security-scanned before you can activate it.',
        confirmLabel: 'Download',
        busyLabel: 'Downloading...',
        action: async function () {
            const resp = await fetch('/api/skills/registry/download', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ skill_id: skillId }) });
            const data = await resp.json();
            if (!data.ok) throw new Error(data.error || 'The download did not finish.');
        }
    });
    if (!done) return;
    if (typeof window.showToast === 'function') window.showToast('Downloaded to quarantine', 'success');
    _closeSkillDetail();
    window._switchSkillsTab('quarantine');
}

async function _scanStoreSkill(skillId) {
    var overlay = window._showScanningOverlay(skillId);
    try {
        var previewResp = await fetch('/api/skills/registry/preview/' + encodeURIComponent(skillId));
        var previewData = await previewResp.json();
        if (!previewData.ok || !previewData.skill || !previewData.skill.skill_md_content) {
            window._removeScanningOverlay();
            if (typeof window.showNotification === 'function') window.showNotification('Could not fetch skill content for scanning', 'error');
            return;
        }
        var scanResp = await fetch('/api/skills/scan', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ skill_id: skillId, raw_instructions: previewData.skill.skill_md_content })
        });
        var scanData = await scanResp.json();
        window._removeScanningOverlay();
        if (scanData.ok) {
            window._showScanResultModal(scanData.verdict, skillId);
        } else {
            if (typeof window.showNotification === 'function') window.showNotification('Scan failed: ' + (scanData.error || 'Unknown error'), 'error');
        }
    } catch (e) {
        window._removeScanningOverlay();
        if (typeof window.showNotification === 'function') window.showNotification('Scan error: ' + e.message, 'error');
    }
}

function _closeSkillDetail() {
    const overlay = document.getElementById('skill-detail-overlay');
    if (overlay) overlay.remove();
}

async function _showSkillDetail(skillId) {
    var _esc = function (str) { return (str || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); };
    var safeId = _esc(skillId);

    var existing = document.getElementById('skill-detail-overlay');
    if (existing) existing.remove();

    var overlay = document.createElement('div');
    overlay.id = 'skill-detail-overlay';
    overlay.className = 'fixed inset-0 bg-black/60 z-50 flex items-center justify-center';
    overlay.style.backdropFilter = 'blur(4px)';
    overlay.onclick = function (e) { if (e.target === overlay) _closeSkillDetail(); };

    var modal = document.createElement('div');
    modal.className = 'bg-[#1a1a2e] border border-gray-700 rounded-xl w-[560px] max-w-[95vw] max-h-[80vh] overflow-hidden flex flex-col shadow-2xl';
    modal.style.animation = 'modal-slide-up 0.2s ease-out';

    modal.innerHTML = '<div class="flex items-center justify-between p-4 border-b border-gray-700 bg-blue-900/10">'
        + '<h2 class="text-sm font-bold text-blue-200 flex items-center gap-2"><i class="fa-solid fa-puzzle-piece text-blue-400"></i> Loading skill...</h2>'
        + '<button onclick="_closeSkillDetail()" class="text-gray-400 hover:text-white text-lg leading-none">&times;</button>'
        + '</div>'
        + '<div class="p-8 flex items-center justify-center"><div class="w-8 h-8 border-3 border-blue-500 border-t-transparent rounded-full animate-spin"></div></div>';

    overlay.appendChild(modal);
    document.body.appendChild(overlay);

    try {
        var resp = await fetch('/api/skills/registry/preview/' + encodeURIComponent(skillId));
        var data = await resp.json();

        if (!data.ok || !data.skill) {
            modal.innerHTML = '<div class="flex items-center justify-between p-4 border-b border-gray-700 bg-red-900/10">'
                + '<h2 class="text-sm font-bold text-red-300 flex items-center gap-2"><i class="fa-solid fa-circle-exclamation"></i> Error</h2>'
                + '<button onclick="_closeSkillDetail()" class="text-gray-400 hover:text-white text-lg leading-none">&times;</button>'
                + '</div>'
                + '<div class="p-6 text-center"><p class="text-xs text-red-400">' + _esc(data.error || 'Failed to load skill details') + '</p>'
                + '<button onclick="_closeSkillDetail()" class="mt-3 text-xs text-blue-400 hover:text-blue-300">Close</button></div>';
            return;
        }

        var sk = data.skill;
        var name = _esc(sk.name || skillId);
        var desc = _esc(sk.description || '');
        var author = _esc(sk.author || '');
        var version = _esc(sk.version || 'latest');
        var tags = (sk.tags || []);
        var reqTools = (sk.required_tools || []);
        var perms = sk.permissions || {};
        var files = (sk.file_manifest || []);
        var riskLevel = sk.risk_level || 'unknown';
        var content = sk.skill_md_content || '';

        var riskColor = riskLevel === 'low' ? 'emerald' : riskLevel === 'medium' ? 'yellow' : riskLevel === 'high' ? 'red' : riskLevel === 'critical' ? 'red' : 'gray';

        var tagChipsHtml = tags.map(function (t) {
            return '<span class="text-[9px] bg-blue-900/40 text-blue-300/80 px-1.5 py-0.5 rounded">' + _esc(t) + '</span>';
        }).join(' ');

        var toolChipsHtml = reqTools.length > 0 ? reqTools.map(function (t) {
            return '<span class="text-[9px] bg-slate-700 text-gray-300 px-1.5 py-0.5 rounded font-mono">' + _esc(t) + '</span>';
        }).join(' ') : '<span class="text-[9px] text-gray-600 italic">None specified</span>';

        var permKeys = Object.keys(perms);
        var permsHtml = permKeys.length > 0 ? permKeys.map(function (k) {
            return '<span class="text-[9px] bg-amber-900/30 text-amber-300/80 px-1.5 py-0.5 rounded">' + _esc(k) + ': ' + _esc(perms[k]) + '</span>';
        }).join(' ') : '<span class="text-[9px] text-gray-600 italic">None declared</span>';

        var filesHtml = files.map(function (f) {
            return '<span class="text-[9px] bg-slate-800 text-gray-400 px-1.5 py-0.5 rounded font-mono">' + _esc(f) + '</span>';
        }).join(' ');

        var contentPreview = '';
        if (content) {
            var safeContent = _esc(content);
            if (safeContent.length > 3000) safeContent = safeContent.substring(0, 3000) + '\n\n... (truncated)';
            contentPreview = '<div class="mt-3">'
                + '<h4 class="text-[10px] font-semibold text-gray-500 uppercase tracking-wider mb-1.5">SKILL.md Content</h4>'
                + '<pre class="bg-black/40 rounded-lg p-3 text-[11px] text-gray-300 font-mono overflow-x-auto whitespace-pre-wrap leading-relaxed max-h-[250px] overflow-y-auto border border-slate-800">' + safeContent + '</pre>'
                + '</div>';
        }

        modal.innerHTML = ''
            + '<div class="flex items-center justify-between p-4 border-b border-gray-700 bg-blue-900/10">'
            + '<div class="flex items-center gap-2 min-w-0">'
            + '<i class="fa-solid fa-puzzle-piece text-blue-400 flex-shrink-0"></i>'
            + '<h2 class="text-sm font-bold text-blue-200 truncate">' + name + '</h2>'
            + (version !== 'latest' ? '<span class="text-[9px] text-gray-500 flex-shrink-0">v' + version + '</span>' : '')
            + '</div>'
            + '<button onclick="_closeSkillDetail()" class="text-gray-400 hover:text-white text-lg leading-none flex-shrink-0 ml-2">&times;</button>'
            + '</div>'
            + '<div class="p-4 overflow-y-auto flex-1 space-y-3">'
            + '<div>'
            + '<p class="text-[9px] text-gray-600 font-mono mb-1">' + safeId + '</p>'
            + (desc ? '<p class="text-xs text-gray-300 leading-relaxed">' + desc + '</p>' : '<p class="text-xs text-gray-600 italic">No description available</p>')
            + '</div>'
            + '<div class="grid grid-cols-2 gap-3">'
            + '<div><h4 class="text-[10px] font-semibold text-gray-500 uppercase tracking-wider mb-1">Author</h4>'
            + '<p class="text-xs text-gray-300">' + (author ? '<i class="fa-solid fa-user text-[8px] text-gray-500 mr-1"></i>' + author : '<span class="text-gray-600 italic">Unknown</span>') + '</p></div>'
            + '<div><h4 class="text-[10px] font-semibold text-gray-500 uppercase tracking-wider mb-1">Risk Level</h4>'
            + '<span class="text-[9px] bg-' + riskColor + '-900/30 text-' + riskColor + '-300 px-1.5 py-0.5 rounded uppercase">' + _esc(riskLevel) + '</span></div>'
            + '</div>'
            + '<div><h4 class="text-[10px] font-semibold text-gray-500 uppercase tracking-wider mb-1">Tags</h4>'
            + '<div class="flex flex-wrap gap-1">' + (tagChipsHtml || '<span class="text-[9px] text-gray-600 italic">None</span>') + '</div></div>'
            + '<div><h4 class="text-[10px] font-semibold text-gray-500 uppercase tracking-wider mb-1">Required Tools</h4>'
            + '<div class="flex flex-wrap gap-1">' + toolChipsHtml + '</div></div>'
            + '<div><h4 class="text-[10px] font-semibold text-gray-500 uppercase tracking-wider mb-1">Permissions</h4>'
            + '<div class="flex flex-wrap gap-1">' + permsHtml + '</div></div>'
            + (files.length > 0 ? '<div><h4 class="text-[10px] font-semibold text-gray-500 uppercase tracking-wider mb-1">Files (' + files.length + ')</h4>'
                + '<div class="flex flex-wrap gap-1">' + filesHtml + '</div></div>' : '')
            + contentPreview
            + '</div>'
            + '<div class="flex items-center justify-between p-3 border-t border-gray-700 bg-slate-900/50">'
            + '<button onclick="_closeSkillDetail()" class="text-gray-400 hover:text-gray-200 px-3 py-1.5 text-xs rounded transition-colors">Close</button>'
            + '<div class="flex items-center gap-2">'
            + (content ? '<button onclick="_scanStoreSkill(\'' + _esc(skillId).replace(/'/g, "\\'") + '\')" '
            + 'class="bg-amber-600/80 hover:bg-amber-500 text-white px-3 py-2 rounded-lg text-xs font-medium flex items-center gap-1.5 transition-colors">'
            + '<i class="fa-solid fa-shield-halved text-[10px]"></i> Scan First</button>' : '')
            + '<button onclick="_previewAndDownload(\'' + _esc(skillId).replace(/'/g, "\\'") + '\')" '
            + 'class="bg-cyan-600 hover:bg-cyan-500 text-white px-4 py-2 rounded-lg text-xs font-medium flex items-center gap-1.5 transition-colors">'
            + '<i class="fa-solid fa-download text-[10px]"></i> Install to Quarantine</button>'
            + '</div>'
            + '</div>';

    } catch (e) {
        modal.innerHTML = '<div class="flex items-center justify-between p-4 border-b border-gray-700 bg-red-900/10">'
            + '<h2 class="text-sm font-bold text-red-300 flex items-center gap-2"><i class="fa-solid fa-circle-exclamation"></i> Connection Error</h2>'
            + '<button onclick="_closeSkillDetail()" class="text-gray-400 hover:text-white text-lg leading-none">&times;</button>'
            + '</div>'
            + '<div class="p-6 text-center"><p class="text-xs text-red-400">' + _esc(e.message) + '</p>'
            + '<button onclick="_closeSkillDetail()" class="mt-3 text-xs text-blue-400 hover:text-blue-300">Close</button></div>';
    }
}

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window._storeSkeletonHtml = _storeSkeletonHtml;
window._renderStoreCard = _renderStoreCard;
window._renderStorePagination = _renderStorePagination;
window._loadSkillStore = _loadSkillStore;
window._onStoreSearchInput = _onStoreSearchInput;
window._clearStoreSearch = _clearStoreSearch;
window._goToStorePage = _goToStorePage;
window._previewAndDownload = _previewAndDownload;
window._scanStoreSkill = _scanStoreSkill;
window._closeSkillDetail = _closeSkillDetail;
window._showSkillDetail = _showSkillDetail;

// ================================================================
// EXPORTS
// ================================================================
export {
    _loadSkillStore,
    _showSkillDetail,
    _closeSkillDetail,
    _previewAndDownload,
};
