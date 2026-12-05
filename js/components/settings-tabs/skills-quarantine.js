// js/components/settings-tabs/skills-quarantine.js
// T6.3b: Scan result modals, scanning overlays, install modal, quarantine list
// Extracted from index.html

// ---- Scan Result Modal ----
function _showScanResultModal(verdict, skillId) {
    const esc = s => (s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    const v = verdict;
    const vUpper = (v.verdict || 'UNKNOWN').toUpperCase();
    const vColor = vUpper === 'CLEAN' ? 'emerald' : vUpper === 'WARNINGS' ? 'amber' : 'red';
    const vIcon = vUpper === 'CLEAN' ? 'fa-shield-check' : vUpper === 'WARNINGS' ? 'fa-triangle-exclamation' : 'fa-shield-xmark';

    let findingsHtml = '';
    if (v.findings && v.findings.length > 0) {
        findingsHtml = '<div class="mt-3 space-y-1.5">'
            + '<h4 class="text-xs font-semibold text-gray-300 mb-1"><i class="fa-solid fa-list-check mr-1"></i>Findings (' + v.findings.length + ')</h4>';
        v.findings.forEach(f => {
            const sevColor = f.severity === 'critical' ? 'red' : f.severity === 'high' ? 'orange' : f.severity === 'medium' ? 'amber' : 'gray';
            findingsHtml += '<div class="bg-slate-900/50 border border-' + sevColor + '-500/20 rounded px-3 py-2 text-xs">'
                + '<span class="text-' + sevColor + '-400 font-semibold uppercase text-[10px]">' + esc(f.severity || 'info') + '</span>'
                + ' <span class="text-gray-500 text-[10px]">[' + esc(f.category || '') + ']</span>'
                + '<p class="text-gray-300 mt-0.5">' + esc(f.description || '') + '</p>'
                + (f.evidence ? '<pre class="text-gray-500 text-[10px] mt-1 whitespace-pre-wrap">' + esc(f.evidence) + '</pre>' : '')
                + '</div>';
        });
        findingsHtml += '</div>';
    }

    let llmHtml = '';
    if (v.llm_review) {
        const lr = v.llm_review;
        const lrVerdict = (lr.verdict || 'N/A').toUpperCase();
        const lrColor = lrVerdict === 'SAFE' ? 'emerald' : lrVerdict === 'SUSPICIOUS' ? 'amber' : lrVerdict === 'MALICIOUS' ? 'red' : 'gray';
        const confColor = (lr.confidence || '').toUpperCase() === 'HIGH' ? 'emerald' : (lr.confidence || '').toUpperCase() === 'LOW' ? 'red' : 'amber';
        const riskScore = lr.risk_score || 0;
        const riskColor = riskScore <= 2 ? 'emerald' : riskScore <= 4 ? 'blue' : riskScore <= 6 ? 'amber' : riskScore <= 8 ? 'orange' : 'red';

        const riskBarHtml = riskScore > 0
            ? '<div class="flex items-center gap-2 mt-1"><div class="flex-1 h-1.5 bg-slate-800 rounded-full overflow-hidden"><div class="h-full bg-' + riskColor + '-500 rounded-full" style="width:' + (riskScore * 10) + '%"></div></div><span class="text-' + riskColor + '-400 font-bold text-[10px]">' + riskScore + '/10</span></div>'
            : '';

        let vectorsHtml = '';
        if (lr.attack_vectors && lr.attack_vectors !== 'none' && lr.attack_vectors !== 'None') {
            const vectors = lr.attack_vectors.split(',').map(v => v.trim()).filter(Boolean);
            if (vectors.length > 0) {
                vectorsHtml = '<div class="mt-2"><span class="text-gray-500 text-[10px]">Attack Vectors:</span><div class="flex flex-wrap gap-1 mt-1">'
                    + vectors.map(av => '<span class="text-[9px] bg-red-900/30 text-red-300/80 px-1.5 py-0.5 rounded">' + esc(av) + '</span>').join('')
                    + '</div></div>';
            }
        }

        llmHtml = '<div class="mt-3 bg-slate-900/50 border border-blue-500/20 rounded-lg p-3">'
            + '<h4 class="text-xs font-semibold text-blue-300 mb-2"><i class="fa-solid fa-brain mr-1"></i>LLM Adversarial Review</h4>'
            + '<div class="space-y-1.5 text-xs">'
            + '<div class="flex items-center gap-3">'
            + '<div><span class="text-gray-500">Verdict:</span> <span class="text-' + lrColor + '-400 font-bold">' + lrVerdict + '</span></div>'
            + (lr.confidence ? '<div><span class="text-gray-500">Confidence:</span> <span class="text-' + confColor + '-400 font-semibold">' + esc(lr.confidence).toUpperCase() + '</span></div>' : '')
            + '</div>'
            + (riskScore > 0 ? '<div><span class="text-gray-500 text-[10px]">Risk Score:</span>' + riskBarHtml + '</div>' : '')
            + (lr.summary ? '<div class="mt-1.5"><span class="text-gray-500">Summary:</span> <span class="text-gray-300">' + esc(lr.summary) + '</span></div>' : '')
            + (lr.reason ? '<div class="mt-1.5 bg-black/20 rounded p-2"><span class="text-gray-500 block text-[10px] mb-0.5">Detailed Analysis:</span><span class="text-gray-300 leading-relaxed">' + esc(lr.reason) + '</span></div>' : '')
            + vectorsHtml
            + (lr.recommendation ? '<div class="mt-2 bg-' + lrColor + '-900/20 border border-' + lrColor + '-500/20 rounded p-2"><span class="text-' + lrColor + '-300 font-semibold text-[10px] block mb-0.5"><i class="fa-solid fa-clipboard-check mr-1"></i>Recommendation</span><span class="text-gray-300">' + esc(lr.recommendation) + '</span></div>' : '')
            + '</div></div>';
    }

    const overlay = document.createElement('div');
    overlay.id = 'scan-result-overlay';
    overlay.className = 'fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center z-[9999] animate-fadeIn';
    overlay.onclick = function(e) { if (e.target === overlay) overlay.remove(); };
    overlay.innerHTML = '<div class="bg-[#1a1d23] border border-' + vColor + '-500/30 rounded-xl shadow-2xl w-[480px] max-w-[90vw] max-h-[80vh] overflow-y-auto">'
        + '<div class="sticky top-0 bg-[#1a1d23] border-b border-slate-700/50 px-5 py-3 flex items-center justify-between">'
        + '<div class="flex items-center gap-2">'
        + '<i class="fa-solid ' + vIcon + ' text-' + vColor + '-400 text-lg"></i>'
        + '<h3 class="text-sm font-bold text-' + vColor + '-300">Security Scan: ' + vUpper + '</h3>'
        + '</div>'
        + '<button onclick="document.getElementById(\'scan-result-overlay\').remove()" class="text-gray-500 hover:text-gray-300 text-lg"><i class="fa-solid fa-xmark"></i></button>'
        + '</div>'
        + '<div class="px-5 py-4">'
        + '<div class="flex items-center gap-4 text-xs text-gray-400 mb-3">'
        + '<span><i class="fa-solid fa-puzzle-piece mr-1"></i>' + esc(skillId) + '</span>'
        + '<span><i class="fa-solid fa-clock mr-1"></i>' + (v.total_duration_ms || 0).toFixed(1) + 'ms</span>'
        + '<span><i class="fa-solid fa-magnifying-glass mr-1"></i>' + (v.findings ? v.findings.length : 0) + ' finding(s)</span>'
        + '</div>'
        + findingsHtml
        + llmHtml
        + '</div>'
        + '<div class="sticky bottom-0 bg-[#1a1d23] border-t border-slate-700/50 px-5 py-3 flex justify-end">'
        + '<button onclick="document.getElementById(\'scan-result-overlay\').remove()" class="bg-' + vColor + '-600 hover:bg-' + vColor + '-500 text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors">Close</button>'
        + '</div>'
        + '</div>';
    document.body.appendChild(overlay);
}

// ---- Scanning Overlay ----
function _showScanningOverlay(skillId) {
    var existing = document.getElementById('scan-progress-overlay');
    if (existing) existing.remove();
    var overlay = document.createElement('div');
    overlay.id = 'scan-progress-overlay';
    overlay.className = 'fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center z-[9999]';
    overlay.innerHTML = '<div class="bg-[#1a1d23] border border-blue-500/30 rounded-xl shadow-2xl px-8 py-6 text-center max-w-xs">'
        + '<div class="relative mx-auto w-12 h-12 mb-4">'
        + '<div class="absolute inset-0 border-3 border-blue-500/20 rounded-full"></div>'
        + '<div class="absolute inset-0 border-3 border-blue-500 border-t-transparent rounded-full animate-spin"></div>'
        + '<i class="fa-solid fa-shield-halved text-blue-400 absolute inset-0 flex items-center justify-center text-lg"></i>'
        + '</div>'
        + '<h3 class="text-sm font-bold text-blue-300 mb-1">Scanning Skill</h3>'
        + '<p class="text-[10px] text-gray-500 font-mono mb-2">' + ((skillId || '').replace(/</g, '&lt;')) + '</p>'
        + '<p class="text-xs text-gray-400">Running static analysis + LLM adversarial review\u2026</p>'
        + '<p class="text-[10px] text-gray-600 mt-2">This may take a few seconds</p>'
        + '</div>';
    document.body.appendChild(overlay);
    return overlay;
}

function _removeScanningOverlay() {
    var el = document.getElementById('scan-progress-overlay');
    if (el) el.remove();
}

// ---- Scan a skill ----
async function _scanSkill(skillId) {
    var overlay = _showScanningOverlay(skillId);
    try {
        const resp = await fetch('/api/skills/scan', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ skill_id: skillId, force: true }) });
        const data = await resp.json();
        _removeScanningOverlay();
        if (data.ok) {
            _showScanResultModal(data.verdict, skillId);
            _loadQuarantineList();
        } else {
            if (typeof window.showToast === 'function') window.showToast('Scan failed: ' + (data.error || 'Unknown error'), 'error');
            else window.SettingsDialog.notice({ title: 'Scan failed', message: data.error || 'Unknown error' });
        }
    } catch (e) {
        _removeScanningOverlay();
        if (typeof window.showToast === 'function') window.showToast('Scan error: ' + e.message, 'error');
        else window.SettingsDialog.notice({ title: 'Scan failed', message: e.message });
    }
}

// ════════════════════════════════════════════════════════════════
// Feature F: Skill Dependency Install UI
// ════════════════════════════════════════════════════════════════

function _closeInstallModal() {
    var el = document.getElementById('skill-install-overlay');
    if (el) el.remove();
}

async function _showInstallModal(skillId) {
    var _esc = function (s) { return (s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); };
    var existing = document.getElementById('skill-install-overlay');
    if (existing) existing.remove();

    var overlay = document.createElement('div');
    overlay.id = 'skill-install-overlay';
    overlay.className = 'fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center z-[9999]';
    overlay.onclick = function (e) { if (e.target === overlay) _closeInstallModal(); };

    overlay.innerHTML = '<div class="bg-[#1a1d23] border border-amber-500/30 rounded-xl shadow-2xl w-[460px] max-w-[90vw] max-h-[80vh] overflow-y-auto">' +
        '<div class="sticky top-0 bg-[#1a1d23] border-b border-slate-700/50 px-5 py-3 flex items-center justify-between">' +
        '<div class="flex items-center gap-2"><i class="fa-solid fa-wrench text-amber-400"></i>' +
        '<h3 class="text-sm font-bold text-amber-300">Install Dependencies</h3></div>' +
        '<button onclick="_closeInstallModal()" class="text-gray-500 hover:text-gray-300 text-lg"><i class="fa-solid fa-xmark"></i></button></div>' +
        '<div class="p-6 flex items-center justify-center"><div class="w-8 h-8 border-3 border-amber-500 border-t-transparent rounded-full animate-spin"></div>' +
        '<span class="ml-3 text-sm text-gray-400">Loading install options...</span></div></div>';
    document.body.appendChild(overlay);

    try {
        var resp = await fetch('/api/skills/install-options/' + encodeURIComponent(skillId));
        var data = await resp.json();

        if (!data.ok || !data.options) {
            overlay.querySelector('div > div:last-child').innerHTML =
                '<div class="p-6 text-center"><i class="fa-solid fa-circle-exclamation text-red-400 text-xl mb-2 block"></i>' +
                '<p class="text-xs text-red-400">' + _esc(data.error || 'Failed to load install options') + '</p>' +
                '<button onclick="_closeInstallModal()" class="mt-3 text-xs text-blue-400 hover:text-blue-300">Close</button></div>';
            return;
        }

        if (data.options.length === 0) {
            overlay.querySelector('div > div:last-child').innerHTML =
                '<div class="p-6 text-center"><i class="fa-solid fa-circle-info text-gray-500 text-xl mb-2 block"></i>' +
                '<p class="text-xs text-gray-400">No install options available for this platform.</p>' +
                '<p class="text-[10px] text-gray-600 mt-2">This skill\'s dependencies may need to be installed manually.</p>' +
                '<button onclick="_closeInstallModal()" class="mt-3 text-xs text-blue-400 hover:text-blue-300">Close</button></div>';
            return;
        }

        var kindIcons = { brew: 'fa-beer-mug-empty', pip: 'fa-python', npm: 'fa-node-js', go: 'fa-golang', winget: 'fa-windows', apt: 'fa-linux', uv: 'fa-bolt', download: 'fa-download' };
        var kindColors = { brew: 'amber', pip: 'blue', npm: 'red', go: 'cyan', winget: 'blue', apt: 'orange', uv: 'violet', download: 'gray' };

        var optionsHtml = data.options.map(function (opt) {
            var icon = kindIcons[opt.kind] || 'fa-box';
            var isFab = ['pip', 'npm', 'go', 'winget'].indexOf(opt.kind) !== -1;
            var iconClass = isFab ? 'fa-brands' : 'fa-solid';
            var color = kindColors[opt.kind] || 'gray';
            var preferred = opt.is_preferred ? '<span class="text-[8px] bg-emerald-700/50 text-emerald-300 px-1.5 py-0.5 rounded-full ml-1.5">RECOMMENDED</span>' : '';
            return '<div class="bg-slate-800/50 border border-' + color + '-500/20 rounded-lg p-3 hover:border-' + color + '-500/40 transition-all">' +
                '<div class="flex items-center justify-between mb-2">' +
                '<div class="flex items-center gap-2">' +
                '<i class="' + iconClass + ' ' + icon + ' text-' + color + '-400 text-sm"></i>' +
                '<span class="text-sm font-medium text-' + color + '-200">' + _esc(opt.kind) + '</span>' +
                preferred + '</div>' +
                '<button onclick="_executeInstall(\'' + _esc(skillId).replace(/'/g, "\\'") + '\', \'' + _esc(opt.kind) + '\')" ' +
                'class="bg-' + color + '-600/80 hover:bg-' + color + '-500 text-white px-3 py-1.5 rounded-md text-[11px] flex items-center gap-1 transition-colors font-medium" ' +
                'id="install-btn-' + _esc(opt.kind) + '">' +
                '<i class="fa-solid fa-play text-[9px]"></i> Install</button></div>' +
                '<div class="flex items-center gap-2 mb-1">' +
                '<span class="text-[10px] text-gray-500">Package:</span>' +
                '<span class="text-[11px] text-gray-300 font-mono">' + _esc(opt.package) + '</span></div>' +
                (opt.command ? '<div class="bg-black/30 rounded px-2.5 py-1.5 mt-1.5">' +
                '<code class="text-[10px] text-gray-400 font-mono break-all">$ ' + _esc(opt.command) + '</code></div>' : '') +
                '</div>';
        }).join('');

        var contentEl = overlay.querySelector('div');
        contentEl.innerHTML =
            '<div class="sticky top-0 bg-[#1a1d23] border-b border-slate-700/50 px-5 py-3 flex items-center justify-between">' +
            '<div class="flex items-center gap-2"><i class="fa-solid fa-wrench text-amber-400"></i>' +
            '<h3 class="text-sm font-bold text-amber-300">Install Dependencies</h3>' +
            '<span class="text-[10px] text-gray-500 font-mono">' + _esc(skillId) + '</span></div>' +
            '<button onclick="_closeInstallModal()" class="text-gray-500 hover:text-gray-300 text-lg"><i class="fa-solid fa-xmark"></i></button></div>' +
            '<div class="px-5 py-4 space-y-3" id="install-options-list">' +
            '<p class="text-xs text-gray-400 mb-1"><i class="fa-solid fa-circle-info text-blue-400/60 text-[10px] mr-1"></i>' +
            'Choose an install method. The command runs in the integrated terminal after explicit approval.</p>' +
            optionsHtml + '</div>' +
            '<div class="sticky bottom-0 bg-[#1a1d23] border-t border-slate-700/50 px-5 py-3 flex justify-end">' +
            '<button onclick="_closeInstallModal()" class="text-gray-400 hover:text-gray-200 px-3 py-1.5 rounded-md text-xs transition-colors">Cancel</button></div>';

    } catch (e) {
        overlay.querySelector('div > div:last-child').innerHTML =
            '<div class="p-6 text-center"><i class="fa-solid fa-wifi text-red-400/60 text-xl mb-2 block"></i>' +
            '<p class="text-xs text-red-400">Connection error: ' + _esc(e.message) + '</p>' +
            '<button onclick="_closeInstallModal()" class="mt-3 text-xs text-blue-400 hover:text-blue-300">Close</button></div>';
    }
}

async function _executeInstall(skillId, installKind) {
    var _esc = function (s) { return (s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); };
    var btn = document.getElementById('install-btn-' + installKind);
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<div class="w-3 h-3 border-2 border-white border-t-transparent rounded-full animate-spin"></div> Installing...';
        btn.classList.add('opacity-70', 'cursor-not-allowed');
    }

    try {
        var resp = await fetch('/api/skills/install', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ skill_id: skillId, install_kind: installKind }),
        });
        var data = await resp.json();

        var resultEl = document.getElementById('install-options-list');
        if (!resultEl) return;

        if (data.ok) {
            resultEl.innerHTML =
                '<div class="text-center py-4">' +
                '<i class="fa-solid fa-circle-check text-emerald-400 text-3xl mb-3 block"></i>' +
                '<h4 class="text-sm font-bold text-emerald-300 mb-2">Installation Successful</h4>' +
                '<p class="text-xs text-gray-400 mb-2">' + _esc(data.message) + '</p>' +
                (data.command ? '<div class="bg-black/30 rounded px-3 py-2 mx-auto max-w-[350px] mb-2">' +
                '<code class="text-[10px] text-gray-500 font-mono break-all">$ ' + _esc(data.command) + '</code></div>' : '') +
                (data.duration_ms ? '<p class="text-[10px] text-gray-600">Completed in ' + (data.duration_ms / 1000).toFixed(1) + 's</p>' : '') +
                (data.warnings && data.warnings.length > 0 ? '<div class="mt-2 space-y-1">' + data.warnings.map(function (w) {
                    return '<p class="text-[10px] text-amber-400"><i class="fa-solid fa-triangle-exclamation text-[8px] mr-1"></i>' + _esc(w) + '</p>';
                }).join('') + '</div>' : '') +
                '</div>';
            if (typeof window.showToast === 'function') window.showToast('Dependencies installed for ' + skillId, 'success');
            setTimeout(function () { _closeInstallModal(); window.loadCustomizations(); }, 2000);
        } else {
            resultEl.innerHTML =
                '<div class="text-center py-4">' +
                '<i class="fa-solid fa-circle-xmark text-red-400 text-3xl mb-3 block"></i>' +
                '<h4 class="text-sm font-bold text-red-300 mb-2">Installation Failed</h4>' +
                '<p class="text-xs text-red-400 mb-2">' + _esc(data.message || data.error || 'Unknown error') + '</p>' +
                (data.command ? '<div class="bg-black/30 rounded px-3 py-2 mx-auto max-w-[350px] mb-2">' +
                '<code class="text-[10px] text-gray-500 font-mono break-all">$ ' + _esc(data.command) + '</code></div>' : '') +
                '<button onclick="_showInstallModal(\'' + _esc(skillId).replace(/'/g, "\\'") + '\')" class="text-xs text-blue-400 hover:text-blue-300 mt-2">Try Again</button>' +
                '</div>';
            if (typeof window.showToast === 'function') window.showToast('Install failed: ' + (data.message || data.error || 'Unknown error'), 'error');
        }
    } catch (e) {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = '<i class="fa-solid fa-play text-[9px]"></i> Install';
            btn.classList.remove('opacity-70', 'cursor-not-allowed');
        }
        if (typeof window.showToast === 'function') window.showToast('Install error: ' + e.message, 'error');
    }
}

// ---- Quarantine List ----
async function _loadQuarantineList() {
    const list = document.getElementById('quarantine-list');
    if (!list) return;
    try {
        const resp = await fetch('/api/skills/quarantine');
        const data = await resp.json();
        if (!data.ok || !data.quarantine || data.quarantine.length === 0) {
            list.innerHTML = '<p class="text-xs text-gray-500 text-center py-4"><i class="fa-solid fa-shield-halved text-lg mb-2 block text-gray-600"></i>No skills in quarantine.</p>';
            return;
        }
        list.innerHTML = data.quarantine.map(function (q) {
            var safeName = (q.name || q.skill_id).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            var safeDesc = (q.description || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            var safeId = (q.skill_id || '').replace(/'/g, "\\'");
            var originLabel = q.origin ? '<span class="text-[8px] text-gray-500">' + (q.origin.registry || '').replace(/</g, '&lt;') + '</span>' : '';
            var metaLine = (q.download_date ? 'Downloaded: ' + new Date(q.download_date).toLocaleDateString() : '') + (q.author ? ' | Author: ' + q.author.replace(/</g, '&lt;') : '');

            return '<div class="bg-slate-800/50 border border-amber-600/20 rounded-lg p-3">'
                + '<div class="flex items-center justify-between mb-1">'
                + '<div class="flex items-center gap-2 flex-wrap">'
                + '<i class="fa-solid fa-shield-halved text-amber-400 text-sm"></i>'
                + '<span class="text-sm font-medium text-amber-200">' + safeName + '</span>'
                + window._skillScanBadge(q.scan_verdict)
                + window._llmVerdictBadge(q.llm_review)
                + originLabel
                + '</div>'
                + '<div class="flex items-center gap-1.5">'
                + '<button onclick="_scanSkill(\'' + safeId + '\')" class="text-gray-400 hover:text-blue-300 text-[10px]" title="Scan"><i class="fa-solid fa-shield-halved"></i> Scan</button>'
                + '<button onclick="_promoteQuarantine(\'' + safeId + '\')" class="bg-emerald-600 hover:bg-emerald-500 text-white px-2 py-1 rounded text-[10px]"><i class="fa-solid fa-check"></i> Activate</button>'
                + '<button onclick="_rejectQuarantine(\'' + safeId + '\')" class="bg-red-600/80 hover:bg-red-500 text-white px-2 py-1 rounded text-[10px]"><i class="fa-solid fa-trash-can"></i></button>'
                + '</div>'
                + '</div>'
                + (safeDesc ? '<p class="text-[11px] text-gray-400">' + safeDesc + '</p>' : '')
                + (metaLine ? '<div class="text-[9px] text-gray-500 mt-1">' + metaLine + '</div>' : '')
                + window._llmReviewBlock(q.llm_review)
                + '</div>';
        }).join('');
    } catch (e) {
        list.innerHTML = '<p class="text-xs text-red-400 text-center py-4">Failed to load quarantine: ' + e.message + '</p>';
    }
}

async function _promoteQuarantine(skillId) {
    let message = '';
    const done = await window.SettingsDialog.confirm({
        title: 'Activate the "' + skillId + '" skill?',
        message: 'It gets a security scan, then moves from quarantine to your active skills.',
        confirmLabel: 'Scan and activate',
        busyLabel: 'Scanning...',
        action: async function () {
            const resp = await fetch('/api/skills/quarantine/promote', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ skill_id: skillId, acknowledge_warnings: true }) });
            const data = await resp.json();
            if (!data.ok) throw new Error(data.message || data.error || 'The skill was not activated.');
            message = data.message || '';
        }
    });
    if (!done) return;
    if (typeof window.showToast === 'function') window.showToast(message || 'Skill activated', 'success');
    window.loadCustomizations(); _loadQuarantineList();
}

async function _rejectQuarantine(skillId) {
    const done = await window.SettingsDialog.confirm({
        danger: true,
        title: 'Delete the "' + skillId + '" skill from quarantine?',
        consequence: 'The downloaded skill is deleted from this PC. To use it later, download it again from the store.',
        confirmLabel: 'Delete skill',
        busyLabel: 'Deleting...',
        cancelLabel: 'Keep it',
        action: async function () {
            const resp = await fetch('/api/skills/quarantine/' + skillId, { method: 'DELETE' });
            const data = await resp.json();
            if (!data.ok) throw new Error(data.message || data.error || 'The skill was not deleted.');
        }
    });
    if (done) _loadQuarantineList();
}

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window._showScanResultModal = _showScanResultModal;
window._showScanningOverlay = _showScanningOverlay;
window._removeScanningOverlay = _removeScanningOverlay;
window._scanSkill = _scanSkill;
window._closeInstallModal = _closeInstallModal;
window._showInstallModal = _showInstallModal;
window._executeInstall = _executeInstall;
window._loadQuarantineList = _loadQuarantineList;
window._promoteQuarantine = _promoteQuarantine;
window._rejectQuarantine = _rejectQuarantine;

// ================================================================
// EXPORTS
// ================================================================
export {
    _showScanResultModal,
    _showScanningOverlay,
    _removeScanningOverlay,
    _scanSkill,
    _loadQuarantineList,
    _promoteQuarantine,
    _rejectQuarantine,
};
