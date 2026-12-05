/**
 * MCP Marketplace — Feature M Frontend
 *
 * Self-contained IIFE module that renders the MCP tab inside the
 * Customizations panel.  Talks to backend endpoints:
 *
 *   GET  /api/mcp/registry          – curated available MCPs
 *   GET  /api/mcp/servers           – installed MCP servers + status
 *   POST /api/mcp/servers           – install a new server
 *   POST /api/mcp/servers/<name>    – lifecycle actions:
 *        { action: "start" | "stop" | "restart" | "uninstall" }
 *
 * Exposed as window.McpMarketplace with a single entry point:
 *   McpMarketplace.render(containerEl)
 */
(function () {
    'use strict';

    // ════════════════════════════════════════════════════════════════
    // STATE
    // ════════════════════════════════════════════════════════════════

    let _registry = [];          // McpRegistryEntry[]
    let _installed = [];         // InstalledMcpServer[]
    let _searchQuery = '';
    let _activeCategory = 'all';
    let _loading = false;
    let _error = null;
    let _container = null;       // Current render target

    // Debounce timer for search input
    let _searchTimer = null;
    const SEARCH_DEBOUNCE_MS = 300;

    // Category definitions
    const CATEGORIES = [
        { id: 'all',       label: 'All' },
        { id: 'ai_ml',     label: 'AI / ML' },
        { id: 'browser',   label: 'Browser' },
        { id: 'database',  label: 'Database' },
        { id: 'dev_tools', label: 'Dev Tools' },
        { id: 'memory',    label: 'Memory' },
        { id: 'messaging', label: 'Messaging' },
        { id: 'other',     label: 'Other' },
    ];

    // Category display labels + colors
    const CATEGORY_STYLES = {
        ai_ml:     { label: 'AI/ML',     cls: 'bg-violet-600/25 text-violet-300' },
        browser:   { label: 'Browser',   cls: 'bg-cyan-600/25 text-cyan-300' },
        database:  { label: 'Database',  cls: 'bg-blue-600/25 text-blue-300' },
        dev_tools: { label: 'Dev Tools', cls: 'bg-amber-600/25 text-amber-300' },
        memory:    { label: 'Memory',    cls: 'bg-purple-600/25 text-purple-300' },
        messaging: { label: 'Messaging', cls: 'bg-pink-600/25 text-pink-300' },
        other:     { label: 'Other',     cls: 'bg-gray-600/25 text-gray-300' },
    };

    // Badge color map
    const BADGE_COLORS = {
        official:  'bg-green-600/30 text-green-300 border-green-500/30',
        verified:  'bg-blue-600/30 text-blue-300 border-blue-500/30',
        community: 'bg-gray-600/30 text-gray-300 border-gray-500/30',
    };

    // Status indicator map
    const STATUS_INDICATORS = {
        running: { dot: 'bg-green-400', label: 'Running', color: 'text-green-400' },
        stopped: { dot: 'bg-gray-500',  label: 'Stopped', color: 'text-gray-400' },
        error:   { dot: 'bg-red-400',   label: 'Error',   color: 'text-red-400' },
    };

    // ════════════════════════════════════════════════════════════════
    // API
    // ════════════════════════════════════════════════════════════════

    async function fetchRegistry() {
        const res = await fetch('/api/mcp/registry');
        if (!res.ok) throw new Error(`Registry fetch failed: ${res.status}`);
        const data = await res.json();
        return data.servers || [];
    }

    async function fetchInstalled() {
        const res = await fetch('/api/mcp/servers');
        if (!res.ok) throw new Error(`Servers fetch failed: ${res.status}`);
        const data = await res.json();
        return data.servers || [];
    }

    async function installServer(registryEntry, envValues) {
        const body = {
            id: registryEntry.id,
            env: envValues || {},
            auto_start: false,
        };
        const res = await fetch('/api/mcp/servers', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.error || `Install failed: ${res.status}`);
        }
        return res.json();
    }

    async function serverAction(name, action) {
        const encoded = encodeURIComponent(name);
        const res = await fetch(`/api/mcp/servers/${encoded}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action }),
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.error || `${action} failed: ${res.status}`);
        }
        return res.json();
    }

    // ════════════════════════════════════════════════════════════════
    // DATA LOADING
    // ════════════════════════════════════════════════════════════════

    async function loadData() {
        _loading = true;
        _error = null;
        _renderSkeleton();

        try {
            const [registry, installed] = await Promise.all([
                fetchRegistry(),
                fetchInstalled(),
            ]);
            _registry = registry;
            _installed = installed;
        } catch (e) {
            _error = e.message || 'Failed to load MCP data';
            console.error('[MCP] Load error:', e);
        } finally {
            _loading = false;
            _renderFull();
        }
    }

    // ════════════════════════════════════════════════════════════════
    // FILTERING
    // ════════════════════════════════════════════════════════════════

    function getFilteredRegistry() {
        const installedNames = new Set(_installed.map(s => s.name.toLowerCase()));
        let entries = _registry.filter(e => !installedNames.has(e.name.toLowerCase()));

        if (_activeCategory !== 'all') {
            entries = entries.filter(e => e.category === _activeCategory);
        }
        if (_searchQuery.trim()) {
            const q = _searchQuery.toLowerCase().trim();
            entries = entries.filter(e =>
                e.name.toLowerCase().includes(q) ||
                e.description.toLowerCase().includes(q) ||
                e.id.toLowerCase().includes(q)
            );
        }
        return entries;
    }

    // ════════════════════════════════════════════════════════════════
    // ESCAPING
    // ════════════════════════════════════════════════════════════════

    function esc(str) {
        if (!str) return '';
        return String(str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    /** Escape for JS string literals inside onclick attributes (single-quoted). */
    function escJs(str) {
        if (!str) return '';
        return String(str).replace(/\\/g, '\\\\').replace(/'/g, "\\'");
    }

    // ════════════════════════════════════════════════════════════════
    // RENDERING — SKELETON (loading state)
    // ════════════════════════════════════════════════════════════════

    function _renderSkeleton() {
        if (!_container) return;
        _container.innerHTML = `
            <div class="space-y-4 animate-pulse">
                <div class="h-8 bg-slate-700/50 rounded w-1/3"></div>
                <div class="grid grid-cols-1 gap-3">
                    <div class="h-20 bg-slate-700/30 rounded-lg"></div>
                    <div class="h-20 bg-slate-700/30 rounded-lg"></div>
                </div>
                <div class="h-8 bg-slate-700/50 rounded w-1/4 mt-6"></div>
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div class="h-24 bg-slate-700/30 rounded-lg"></div>
                    <div class="h-24 bg-slate-700/30 rounded-lg"></div>
                    <div class="h-24 bg-slate-700/30 rounded-lg"></div>
                    <div class="h-24 bg-slate-700/30 rounded-lg"></div>
                </div>
            </div>`;
    }

    // ════════════════════════════════════════════════════════════════
    // RENDERING — FULL
    // ════════════════════════════════════════════════════════════════

    function _renderFull() {
        if (!_container) return;

        if (_error) {
            _container.innerHTML = `
                <div class="flex flex-col items-center justify-center py-12 text-center">
                    <i class="fa-solid fa-triangle-exclamation text-3xl text-red-400 mb-3"></i>
                    <p class="text-red-300 text-sm font-medium mb-1">Failed to load MCP Marketplace</p>
                    <p class="text-gray-500 text-xs mb-4">${esc(_error)}</p>
                    <button onclick="McpMarketplace.refresh()"
                        class="px-3 py-1.5 text-xs bg-slate-700 hover:bg-slate-600 text-gray-300 rounded-lg transition-colors">
                        <i class="fa-solid fa-rotate-right mr-1"></i>Retry
                    </button>
                </div>`;
            return;
        }

        const totalTools = _installed.reduce((sum, s) => sum + (s.tools ? s.tools.length : 0), 0);

        let html = '';

        // ── Installed MCPs Section ──
        html += `
            <div class="mb-6">
                <div class="flex items-center justify-between mb-3">
                    <h4 class="text-sm font-bold text-indigo-300 flex items-center gap-2">
                        <i class="fa-solid fa-server"></i> Installed MCPs
                        <span class="text-[10px] bg-indigo-600/25 text-indigo-300 px-2 py-0.5 rounded-full font-normal">
                            ${_installed.length} server${_installed.length !== 1 ? 's' : ''} · ${totalTools} tool${totalTools !== 1 ? 's' : ''}
                        </span>
                    </h4>
                    <button onclick="McpMarketplace.refresh()"
                        class="text-xs text-gray-400 hover:text-gray-200 transition-colors"
                        title="Refresh">
                        <i class="fa-solid fa-rotate-right"></i>
                    </button>
                </div>`;

        if (_installed.length === 0) {
            html += `
                <div class="border border-dashed border-slate-600 rounded-lg p-6 text-center">
                    <i class="fa-solid fa-plug text-2xl text-gray-600 mb-2"></i>
                    <p class="text-gray-500 text-xs">No MCP servers installed yet.</p>
                    <p class="text-gray-600 text-[10px] mt-1">Browse the marketplace below to get started.</p>
                </div>`;
        } else {
            html += '<div class="space-y-2">';
            _installed.forEach(server => {
                html += _renderInstalledCard(server);
            });
            html += '</div>';
        }

        html += '</div>';

        // ── Available MCPs Section ──
        html += `
            <div>
                <div class="flex items-center justify-between mb-3">
                    <h4 class="text-sm font-bold text-emerald-300 flex items-center gap-2">
                        <i class="fa-solid fa-store"></i> Available MCPs
                    </h4>
                </div>`;

        // Search bar
        html += `
            <div class="relative mb-3">
                <i class="fa-solid fa-magnifying-glass absolute left-3 top-1/2 -translate-y-1/2 text-gray-500 text-xs"></i>
                <input type="text" id="mcp-search-input"
                    placeholder="Search MCP servers..."
                    value="${esc(_searchQuery)}"
                    oninput="McpMarketplace._onSearch(this.value)"
                    class="w-full pl-8 pr-3 py-2 text-xs bg-slate-800/70 border border-slate-600/50 rounded-lg
                           text-gray-200 placeholder-gray-500 focus:outline-none focus:border-indigo-500/50
                           focus:ring-1 focus:ring-indigo-500/30 transition-all">
            </div>`;

        // Category pills
        html += '<div class="flex flex-wrap gap-1.5 mb-3">';
        CATEGORIES.forEach(cat => {
            const isActive = _activeCategory === cat.id;
            const cls = isActive
                ? 'bg-emerald-600/30 text-emerald-300 ring-1 ring-emerald-500/50'
                : 'bg-slate-700/50 text-gray-400 hover:text-gray-200 hover:bg-slate-600/50';
            html += `<button onclick="McpMarketplace._onCategory('${cat.id}')"
                class="px-2.5 py-1 text-[11px] font-medium rounded-md transition-all ${cls}">${esc(cat.label)}</button>`;
        });
        html += '</div>';

        // Registry cards
        const filtered = getFilteredRegistry();
        if (filtered.length === 0) {
            html += `
                <div class="border border-dashed border-slate-600 rounded-lg p-6 text-center">
                    <i class="fa-solid fa-search text-2xl text-gray-600 mb-2"></i>
                    <p class="text-gray-500 text-xs">No matching MCP servers found.</p>
                    ${_searchQuery ? '<p class="text-gray-600 text-[10px] mt-1">Try a different search term or category.</p>' : ''}
                </div>`;
        } else {
            html += '<div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">';
            filtered.forEach(entry => {
                html += _renderRegistryCard(entry);
            });
            html += '</div>';
        }

        html += '</div>';

        _container.innerHTML = html;

        // Restore search input focus + cursor position
        const searchEl = document.getElementById('mcp-search-input');
        if (searchEl && _searchQuery) {
            searchEl.focus();
            searchEl.setSelectionRange(_searchQuery.length, _searchQuery.length);
        }
    }

    // ════════════════════════════════════════════════════════════════
    // RENDERING — INSTALLED CARD
    // ════════════════════════════════════════════════════════════════

    function _renderInstalledCard(server) {
        const status = STATUS_INDICATORS[server.status] || STATUS_INDICATORS.stopped;
        const toolCount = server.tools ? server.tools.length : 0;
        const nameHtml = esc(server.name);
        const nameJs = escJs(server.name);
        const cmd = esc([server.command, ...(server.args || [])].join(' '));
        const errorHtml = server.error
            ? `<div class="mt-1.5 px-2 py-1 bg-red-900/20 border border-red-500/20 rounded text-red-400/80 text-[10px] truncate" title="${esc(server.error)}"><i class="fa-solid fa-circle-exclamation mr-1"></i>${esc(server.error)}</div>`
            : '';
        const envKeys = server.env ? Object.keys(server.env) : [];
        const envBadge = envKeys.length
            ? `<span class="text-[9px] text-gray-500 ml-1">${envKeys.length} env</span>`
            : '';
        const envEditBtn = envKeys.length
            ? `<button onclick="McpMarketplace._editEnv('${nameJs}')" class="px-1.5 py-0.5 text-[10px] bg-indigo-600/20 text-indigo-300 border border-indigo-500/20 rounded hover:bg-indigo-600/40 transition-colors" title="Edit environment variables"><i class="fa-solid fa-key mr-0.5"></i>Env</button>`
            : '';
        const pidHtml = server.pid
            ? `<span class="text-[9px] text-gray-600 ml-1">PID ${server.pid}</span>`
            : '';
        const isRunning = server.status === 'running';
        const isStopped = server.status !== 'running';
        const autoStartChecked = server.auto_start ? 'checked' : '';

        // Action buttons based on status
        const startBtn = isStopped
            ? `<button onclick="McpMarketplace._serverAction('${nameJs}','start')" class="px-1.5 py-0.5 text-[10px] bg-emerald-600/20 text-emerald-300 border border-emerald-500/20 rounded hover:bg-emerald-600/40 transition-colors" title="Start"><i class="fa-solid fa-play mr-0.5"></i>Start</button>`
            : '';
        const stopBtn = isRunning
            ? `<button onclick="McpMarketplace._serverAction('${nameJs}','stop')" class="px-1.5 py-0.5 text-[10px] bg-red-600/20 text-red-300 border border-red-500/20 rounded hover:bg-red-600/40 transition-colors" title="Stop"><i class="fa-solid fa-stop mr-0.5"></i>Stop</button>`
            : '';
        const restartBtn = `<button onclick="McpMarketplace._serverAction('${nameJs}','restart')" class="px-1.5 py-0.5 text-[10px] bg-amber-600/20 text-amber-300 border border-amber-500/20 rounded hover:bg-amber-600/40 transition-colors" title="Restart"><i class="fa-solid fa-rotate mr-0.5"></i>Restart</button>`;
        const uninstallBtn = `<button onclick="McpMarketplace._confirmUninstall('${nameJs}')" class="px-1.5 py-0.5 text-[10px] bg-slate-700/50 text-gray-400 border border-slate-600/30 rounded hover:bg-red-600/30 hover:text-red-300 hover:border-red-500/30 transition-colors" title="Uninstall"><i class="fa-solid fa-trash-can"></i></button>`;

        return `
            <div class="bg-slate-800/60 border border-slate-700/50 rounded-lg p-3 hover:border-slate-600/70 transition-colors">
                <div class="flex items-start gap-2.5">
                    <div class="w-8 h-8 rounded-md bg-indigo-600/20 border border-indigo-500/20 flex items-center justify-center flex-shrink-0">
                        <span class="text-sm">${_getIcon(server)}</span>
                    </div>
                    <div class="min-w-0 flex-1">
                        <div class="flex items-center gap-2 flex-wrap">
                            <span class="text-xs font-semibold text-gray-200">${nameHtml}</span>
                            <span class="inline-flex items-center gap-1 ${status.color} text-[10px]">
                                <span class="w-1.5 h-1.5 rounded-full ${status.dot} ${isRunning ? 'animate-pulse' : ''}"></span>
                                ${status.label}
                            </span>
                            <span class="text-[10px] text-gray-500">${toolCount} tool${toolCount !== 1 ? 's' : ''}</span>
                            ${envBadge}${pidHtml}
                        </div>
                        <p class="text-[10px] text-gray-500 truncate mt-0.5" title="${cmd}"><code>${cmd}</code></p>
                        ${errorHtml}
                        <div class="flex items-center gap-1.5 mt-2 flex-wrap">
                            ${startBtn}${stopBtn}${restartBtn}${envEditBtn}${uninstallBtn}
                            <label class="inline-flex items-center gap-1 ml-auto text-[10px] text-gray-500 cursor-pointer select-none" title="Auto-start on HyperRelay launch">
                                <input type="checkbox" ${autoStartChecked} disabled
                                    class="w-3 h-3 rounded border-gray-600 bg-slate-700 text-indigo-500 focus:ring-0">
                                Auto-start
                            </label>
                        </div>
                    </div>
                </div>
            </div>`;
    }

    // ════════════════════════════════════════════════════════════════
    // RENDERING — REGISTRY CARD
    // ════════════════════════════════════════════════════════════════

    function _renderRegistryCard(entry) {
        const badge = BADGE_COLORS[entry.badge] || BADGE_COLORS.community;
        const badgeLabel = entry.badge === 'official' ? '✅ Official' : entry.badge === 'verified' ? '✅ Verified' : 'Community';
        const toolHint = entry.tool_count ? `${entry.tool_count} tool${entry.tool_count !== 1 ? 's' : ''}` : '';
        const hasEnv = entry.default_env && Object.keys(entry.default_env).length > 0;
        const catStyle = CATEGORY_STYLES[entry.category] || CATEGORY_STYLES.other;

        return `
            <div class="bg-slate-800/40 border border-slate-700/40 rounded-lg p-3 hover:border-emerald-500/30 transition-all">
                <div class="flex items-start gap-2.5">
                    <div class="w-9 h-9 rounded-md flex items-center justify-center flex-shrink-0 text-sm font-bold"
                         style="background: ${esc(entry.initials_color)}22; border: 1px solid ${esc(entry.initials_color)}44; color: ${esc(entry.initials_color)}">
                        ${entry.icon ? `<span class="text-base">${esc(entry.icon)}</span>` : esc(entry.initials)}
                    </div>
                    <div class="min-w-0 flex-1">
                        <div class="flex items-center gap-2 mb-0.5 flex-wrap">
                            <span class="text-xs font-semibold text-gray-200">${esc(entry.name)}</span>
                            <span class="text-[9px] px-1.5 py-0.5 rounded border ${badge}">${badgeLabel}</span>
                            <span class="text-[9px] px-1.5 py-0.5 rounded ${catStyle.cls}">${catStyle.label}</span>
                        </div>
                        <p class="text-[11px] text-gray-400 leading-snug line-clamp-2 mb-2">${esc(entry.description)}</p>
                        <div class="flex items-center justify-between">
                            <div class="flex items-center gap-2 text-[10px] text-gray-500">
                                ${toolHint ? `<span><i class="fa-solid fa-wrench mr-0.5"></i>${toolHint}</span>` : ''}
                                ${hasEnv ? '<span><i class="fa-solid fa-key mr-0.5"></i>Requires config</span>' : ''}
                            </div>
                            <button onclick="McpMarketplace._onInstall('${esc(entry.id)}')"
                                class="px-2.5 py-1 text-[11px] font-medium bg-emerald-600/20 text-emerald-300
                                       border border-emerald-500/30 rounded-md hover:bg-emerald-600/40
                                       hover:border-emerald-500/50 transition-all">
                                <i class="fa-solid fa-download mr-1"></i>Install
                            </button>
                        </div>
                    </div>
                </div>
            </div>`;
    }

    // ════════════════════════════════════════════════════════════════
    // HELPERS
    // ════════════════════════════════════════════════════════════════

    function _getIcon(server) {
        // Try to match against registry for icon
        const match = _registry.find(e => e.name.toLowerCase() === server.name.toLowerCase());
        if (match && match.icon) return match.icon;
        if (match && match.initials) return `<span class="text-[10px] font-bold" style="color:${esc(match.initials_color)}">${esc(match.initials)}</span>`;
        // Fallback: first 2 chars
        return server.name.substring(0, 2).toUpperCase();
    }

    // ════════════════════════════════════════════════════════════════
    // INSTALL FLOW (with env var modal)
    // ════════════════════════════════════════════════════════════════

    function _onInstall(registryId) {
        const entry = _registry.find(e => e.id === registryId);
        if (!entry) return;

        const envKeys = entry.default_env ? Object.keys(entry.default_env) : [];

        if (envKeys.length === 0) {
            // No env vars needed — install directly
            _doInstall(entry, {});
            return;
        }

        // Show env var configuration modal
        _showEnvModal(entry, envKeys);
    }

    function _showEnvModal(entry, envKeys) {
        // Remove existing modal if any
        const existing = document.getElementById('mcp-env-modal');
        if (existing) existing.remove();

        let fieldsHtml = '';
        envKeys.forEach(key => {
            fieldsHtml += `
                <div class="space-y-1">
                    <label class="text-[11px] font-medium text-gray-300">${esc(key)}</label>
                    <input type="text" data-env-key="${esc(key)}"
                        placeholder="Enter value..."
                        class="w-full px-3 py-1.5 text-xs bg-slate-800 border border-slate-600/50 rounded-md
                               text-gray-200 placeholder-gray-600 focus:outline-none focus:border-indigo-500/50
                               focus:ring-1 focus:ring-indigo-500/30 transition-all font-mono">
                </div>`;
        });

        const modal = document.createElement('div');
        modal.id = 'mcp-env-modal';
        modal.className = 'fixed inset-0 z-[10000] flex items-center justify-center bg-black/60 backdrop-blur-sm';
        modal.innerHTML = `
            <div class="bg-slate-800 border border-slate-600/50 rounded-xl shadow-2xl w-full max-w-md mx-4 overflow-hidden">
                <div class="px-5 py-4 border-b border-slate-700/50">
                    <h3 class="text-sm font-bold text-gray-200 flex items-center gap-2">
                        <i class="fa-solid fa-key text-amber-400"></i>
                        Configure ${esc(entry.name)}
                    </h3>
                    <p class="text-[11px] text-gray-400 mt-1">
                        This MCP server requires environment variables to function.
                    </p>
                </div>
                <div class="px-5 py-4 space-y-3">
                    ${fieldsHtml}
                </div>
                <div class="px-5 py-3 border-t border-slate-700/50 flex justify-end gap-2">
                    <button onclick="McpMarketplace._closeEnvModal()"
                        class="px-3 py-1.5 text-xs text-gray-400 hover:text-gray-200 bg-slate-700/50
                               hover:bg-slate-700 rounded-md transition-colors">Cancel</button>
                    <button onclick="McpMarketplace._submitEnvModal('${esc(entry.id)}')"
                        class="px-4 py-1.5 text-xs font-medium bg-emerald-600/30 text-emerald-300
                               border border-emerald-500/30 rounded-md hover:bg-emerald-600/50
                               transition-all">
                        <i class="fa-solid fa-download mr-1"></i>Install
                    </button>
                </div>
            </div>`;

        // Close on backdrop click
        modal.addEventListener('click', function (e) {
            if (e.target === modal) _closeEnvModal();
        });

        document.body.appendChild(modal);

        // Focus first input
        const firstInput = modal.querySelector('input');
        if (firstInput) firstInput.focus();
    }

    function _closeEnvModal() {
        const modal = document.getElementById('mcp-env-modal');
        if (modal) modal.remove();
    }

    function _submitEnvModal(registryId) {
        const entry = _registry.find(e => e.id === registryId);
        if (!entry) return;

        const modal = document.getElementById('mcp-env-modal');
        if (!modal) return;

        const envValues = {};
        let allFilled = true;
        modal.querySelectorAll('[data-env-key]').forEach(input => {
            const key = input.dataset.envKey;
            const val = input.value.trim();
            if (!val) {
                allFilled = false;
                input.classList.add('border-red-500/50');
                input.classList.remove('border-slate-600/50');
            } else {
                envValues[key] = val;
                input.classList.remove('border-red-500/50');
                input.classList.add('border-slate-600/50');
            }
        });

        if (!allFilled) {
            // Show inline validation hint
            let hint = modal.querySelector('.mcp-env-hint');
            if (!hint) {
                hint = document.createElement('p');
                hint.className = 'mcp-env-hint text-[10px] text-red-400 mt-1 px-5';
                hint.textContent = 'All environment variables are required.';
                modal.querySelector('.bg-slate-800').insertBefore(hint, modal.querySelector('.border-t'));
            }
            return;
        }

        _closeEnvModal();
        _doInstall(entry, envValues);
    }

    async function _doInstall(entry, envValues) {
        // Show inline loading state
        const btn = _container && _container.querySelector(`button[onclick*="_onInstall('${entry.id}')"]`);
        if (btn) {
            btn.disabled = true;
            btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin mr-1"></i>Installing...';
        }

        try {
            await installServer(entry, envValues);
            if (typeof showNotification === 'function') {
                showNotification(`${entry.name} installed successfully`, 'success');
            }
            await loadData();
        } catch (e) {
            console.error('[MCP] Install error:', e);
            if (typeof showNotification === 'function') {
                showNotification(`Failed to install ${entry.name}: ${e.message}`, 'error');
            } else {
                // Fallback
                _error = e.message;
                _renderFull();
            }
        }
    }

    // ════════════════════════════════════════════════════════════════
    // UNINSTALL FLOW
    // ════════════════════════════════════════════════════════════════

    async function _confirmUninstall(name) {
        // TODO: EXTRACT (file is over the soft limit; S3 swaps the browser confirm only)
        if (!(await window.SettingsDialog.confirm({
            danger: true,
            title: `Uninstall the "${name}" MCP server?`,
            consequence: 'The server stops and its configuration is removed. Its tools leave your chats until you install it again.',
            confirmLabel: 'Uninstall',
            cancelLabel: 'Keep server'
        }))) {
            return;
        }

        try {
            await serverAction(name, 'uninstall');
            if (typeof showNotification === 'function') {
                showNotification(`${name} uninstalled`, 'success');
            }
            await loadData();
        } catch (e) {
            console.error('[MCP] Uninstall error:', e);
            if (typeof showNotification === 'function') {
                showNotification(`Failed to uninstall ${name}: ${e.message}`, 'error');
            }
        }
    }

    async function _serverAction(name, action) {
        try {
            await serverAction(name, action);
            const labels = { start: 'started', stop: 'stopped', restart: 'restarted' };
            if (typeof showNotification === 'function') {
                showNotification(`${name} ${labels[action] || action}`, 'success');
            }
            await loadData();
        } catch (e) {
            console.error(`[MCP] ${action} error:`, e);
            if (typeof showNotification === 'function') {
                showNotification(`Failed to ${action} ${name}: ${e.message}`, 'error');
            }
        }
    }

    // ════════════════════════════════════════════════════════════════
    // EDIT ENV VARS (T1.0 §2A)
    // ════════════════════════════════════════════════════════════════

    function _editEnv(serverName) {
        const server = _installed.find(s => s.name === serverName);
        if (!server || !server.env) return;

        const envKeys = Object.keys(server.env);
        if (envKeys.length === 0) return;

        // Remove existing modal
        const existing = document.getElementById('mcp-edit-env-modal');
        if (existing) existing.remove();

        let fieldsHtml = '';
        envKeys.forEach(key => {
            const val = String(server.env[key] || '');
            const masked = val ? '\u2022'.repeat(Math.min(val.length, 20)) : '';
            fieldsHtml += `
                <div class="space-y-1">
                    <label class="text-[11px] font-medium text-gray-300">${esc(key)}</label>
                    <div class="flex gap-1.5">
                        <input type="password" data-env-key="${esc(key)}"
                            placeholder="${masked || 'Enter value\u2026'}"
                            class="flex-1 px-3 py-1.5 text-xs bg-slate-800 border border-slate-600/50 rounded-md
                                   text-gray-200 placeholder-gray-600 focus:outline-none focus:border-indigo-500/50
                                   focus:ring-1 focus:ring-indigo-500/30 transition-all font-mono">
                        <button onclick="this.previousElementSibling.type = this.previousElementSibling.type === 'password' ? 'text' : 'password'"
                            class="px-2 py-1 text-[10px] bg-slate-700/50 text-gray-400 border border-slate-600/30 rounded hover:bg-slate-600/50 transition-colors"
                            title="Toggle visibility"><i class="fa-solid fa-eye"></i></button>
                    </div>
                    <p class="text-[9px] text-gray-600">${val ? 'Current value set. Leave blank to keep unchanged.' : 'No value set.'}</p>
                </div>`;
        });

        const modal = document.createElement('div');
        modal.id = 'mcp-edit-env-modal';
        modal.className = 'fixed inset-0 z-[10000] flex items-center justify-center bg-black/60 backdrop-blur-sm';
        modal.innerHTML = `
            <div class="bg-slate-800 border border-slate-600/50 rounded-xl shadow-2xl w-full max-w-md mx-4 overflow-hidden">
                <div class="px-5 py-4 border-b border-slate-700/50">
                    <h3 class="text-sm font-bold text-gray-200 flex items-center gap-2">
                        <i class="fa-solid fa-key text-indigo-400"></i>
                        Edit Environment — ${esc(serverName)}
                    </h3>
                    <p class="text-[11px] text-gray-400 mt-1">
                        Update environment variables. The server may need a restart to pick up changes.
                    </p>
                </div>
                <div class="px-5 py-4 space-y-3 max-h-[50vh] overflow-y-auto">
                    ${fieldsHtml}
                </div>
                <div class="px-5 py-3 border-t border-slate-700/50 flex justify-end gap-2">
                    <button onclick="McpMarketplace._closeEditEnvModal()"
                        class="px-3 py-1.5 text-xs text-gray-400 hover:text-gray-200 bg-slate-700/50
                               hover:bg-slate-700 rounded-md transition-colors">Cancel</button>
                    <button onclick="McpMarketplace._submitEditEnvModal('${escJs(serverName)}')"
                        class="px-4 py-1.5 text-xs font-medium bg-indigo-600/30 text-indigo-300
                               border border-indigo-500/30 rounded-md hover:bg-indigo-600/50
                               transition-all">
                        <i class="fa-solid fa-save mr-1"></i>Save
                    </button>
                </div>
            </div>`;

        modal.addEventListener('click', function (e) {
            if (e.target === modal) _closeEditEnvModal();
        });

        document.body.appendChild(modal);
        const firstInput = modal.querySelector('input');
        if (firstInput) firstInput.focus();
    }

    function _closeEditEnvModal() {
        const modal = document.getElementById('mcp-edit-env-modal');
        if (modal) modal.remove();
    }

    async function _submitEditEnvModal(serverName) {
        const modal = document.getElementById('mcp-edit-env-modal');
        if (!modal) return;

        const envUpdates = {};
        let hasUpdates = false;
        modal.querySelectorAll('[data-env-key]').forEach(input => {
            const key = input.dataset.envKey;
            const val = input.value.trim();
            if (val) {
                envUpdates[key] = val;
                hasUpdates = true;
            }
        });

        if (!hasUpdates) {
            _closeEditEnvModal();
            if (typeof showNotification === 'function') {
                showNotification('No changes to save', 'info');
            }
            return;
        }

        // Disable save button
        const saveBtn = modal.querySelector('button[onclick*="_submitEditEnvModal"]');
        if (saveBtn) {
            saveBtn.disabled = true;
            saveBtn.innerHTML = '<i class="fa-solid fa-spinner fa-spin mr-1"></i>Saving\u2026';
        }

        try {
            const res = await fetch('/api/mcp/env', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ server_name: serverName, env: envUpdates }),
            });
            const data = await res.json();
            if (data.ok) {
                _closeEditEnvModal();
                if (typeof showNotification === 'function') {
                    showNotification(`Updated ${data.updated_keys.length} env var(s) for ${serverName}`, 'success');
                }
                await loadData();
            } else {
                throw new Error(data.error || 'Save failed');
            }
        } catch (e) {
            console.error('[MCP] Env update error:', e);
            if (typeof showNotification === 'function') {
                showNotification(`Failed to update env: ${e.message}`, 'error');
            }
            if (saveBtn) {
                saveBtn.disabled = false;
                saveBtn.innerHTML = '<i class="fa-solid fa-save mr-1"></i>Save';
            }
        }
    }

    // ════════════════════════════════════════════════════════════════
    // EVENT HANDLERS
    // ════════════════════════════════════════════════════════════════

    function _onSearch(value) {
        clearTimeout(_searchTimer);
        _searchTimer = setTimeout(() => {
            _searchQuery = value;
            _renderFull();
        }, SEARCH_DEBOUNCE_MS);
    }

    function _onCategory(catId) {
        _activeCategory = catId;
        _renderFull();
    }

    // ════════════════════════════════════════════════════════════════
    // PUBLIC API
    // ════════════════════════════════════════════════════════════════

    function render(containerEl) {
        _container = containerEl;
        loadData();
    }

    function refresh() {
        if (_container) loadData();
    }

    window.McpMarketplace = {
        render: render,
        refresh: refresh,
        get _container() { return _container; },
        // Internal handlers exposed for onclick attributes
        _onSearch: _onSearch,
        _onCategory: _onCategory,
        _onInstall: _onInstall,
        _closeEnvModal: _closeEnvModal,
        _submitEnvModal: _submitEnvModal,
        _confirmUninstall: _confirmUninstall,
        _serverAction: _serverAction,
        _editEnv: _editEnv,
        _closeEditEnvModal: _closeEditEnvModal,
        _submitEditEnvModal: _submitEditEnvModal,
    };
})();
