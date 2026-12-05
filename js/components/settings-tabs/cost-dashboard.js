// js/components/settings-tabs/cost-dashboard.js
// T0 Phase B: Cost Optimization Dashboard — Cache Telemetry Panel
// Shows cache hit rates, token savings, and per-provider breakdowns.

/**
 * Render the cost dashboard inside the settings tab content container.
 */
async function renderCostDashboard() {
    const container = document.getElementById('settings-tab-content');
    if (!container) return;

    container.innerHTML = `
        <div class="space-y-4">
            <div class="flex items-center justify-between mb-2">
                <h3 class="text-lg font-semibold text-white flex items-center gap-2">
                    <i class="fa-solid fa-chart-line text-green-400"></i>
                    Cache Performance Dashboard
                </h3>
                <div class="flex items-center gap-2">
                    <select id="cost-period-select" onchange="window._costDashboard.refresh()"
                        class="bg-[#1e1e1e] border border-gray-600 rounded px-3 py-1.5 text-sm text-gray-200 focus:outline-none focus:border-purple-500">
                        <option value="session">This Session</option>
                        <option value="day">Last 24h</option>
                        <option value="week" selected>Last 7 Days</option>
                        <option value="all">All Time</option>
                    </select>
                    <button onclick="window._costDashboard.refresh()"
                        class="bg-slate-700 hover:bg-slate-600 text-white px-3 py-1.5 rounded text-sm transition-all">
                        <i class="fa-solid fa-arrows-rotate"></i>
                    </button>
                </div>
            </div>
            <div id="cost-dashboard-content">
                <div class="text-center py-8 text-gray-400">
                    <i class="fa-solid fa-spinner fa-spin text-2xl mb-2"></i>
                    <p class="text-sm">Loading telemetry data...</p>
                </div>
            </div>
        </div>
    `;

    await _fetchAndRender();
}

async function _fetchAndRender() {
    const periodEl = document.getElementById('cost-period-select');
    const period = periodEl ? periodEl.value : 'week';

    const contentEl = document.getElementById('cost-dashboard-content');
    if (!contentEl) return;

    try {
        const res = await fetch(`/api/cost/summary?period=${period}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();

        if (!data.ok) {
            contentEl.innerHTML = `<p class="text-red-400 text-sm">Error: ${data.error || 'Unknown'}</p>`;
            return;
        }

        contentEl.innerHTML = _buildDashboardHTML(data);
    } catch (err) {
        contentEl.innerHTML = `
            <div class="bg-yellow-900/20 border border-yellow-600/30 rounded-lg p-4 text-center">
                <i class="fa-solid fa-triangle-exclamation text-yellow-400 text-xl mb-2"></i>
                <p class="text-sm text-yellow-200">No telemetry data yet.</p>
                <p class="text-xs text-gray-400 mt-1">Cache data appears after the first LLM request with the server running.</p>
            </div>
        `;
    }
}

function _buildDashboardHTML(data) {
    const t = data.totals || {};
    const byProvider = data.by_provider || {};
    const byDay = data.by_day || [];
    const recordCount = data.record_count || 0;

    if (recordCount === 0) {
        return `
            <div class="bg-slate-800/50 border border-gray-700 rounded-lg p-6 text-center">
                <i class="fa-solid fa-database text-gray-500 text-3xl mb-3"></i>
                <p class="text-gray-300 font-medium">No telemetry data for this period</p>
                <p class="text-xs text-gray-500 mt-1">Cache telemetry is logged automatically with each LLM request.</p>
            </div>
        `;
    }

    let html = '';

    // ── Summary Cards Row ──
    html += `<div class="grid grid-cols-2 md:grid-cols-4 gap-3 mb-4">`;
    html += _summaryCard('Total Requests', recordCount.toLocaleString(), 'fa-message', 'blue');
    html += _summaryCard('Cache Hit Rate', `${(t.cache_hit_rate * 100).toFixed(1)}%`, 'fa-bolt', _hitRateColor(t.cache_hit_rate));
    html += _summaryCard('Tokens Cached', _formatTokens(t.cached_tokens), 'fa-database', 'purple');
    html += _summaryCard('Est. Savings', `$${(t.estimated_savings_usd || 0).toFixed(4)}`, 'fa-piggy-bank', 'green');
    html += `</div>`;

    // ── Token Breakdown ──
    html += `
        <div class="bg-slate-800/50 border border-gray-700 rounded-lg p-4 mb-4">
            <h4 class="text-sm font-semibold text-gray-300 mb-3 flex items-center gap-2">
                <i class="fa-solid fa-chart-pie text-purple-400"></i> Token Breakdown
            </h4>
            <div class="grid grid-cols-2 md:grid-cols-4 gap-3 text-center">
                ${_tokenStat('Input', t.total_input_tokens, 'text-blue-300')}
                ${_tokenStat('Cached (Read)', t.cached_tokens, 'text-green-300')}
                ${_tokenStat('Cache Write', t.cache_write_tokens, 'text-yellow-300')}
                ${_tokenStat('Output', t.output_tokens, 'text-purple-300')}
            </div>
            ${_cacheBar(t)}
        </div>
    `;

    // ── Per-Provider Breakdown ──
    const providerEntries = Object.entries(byProvider);
    if (providerEntries.length > 0) {
        html += `
            <div class="bg-slate-800/50 border border-gray-700 rounded-lg p-4 mb-4">
                <h4 class="text-sm font-semibold text-gray-300 mb-3 flex items-center gap-2">
                    <i class="fa-solid fa-server text-blue-400"></i> Per-Provider Performance
                </h4>
                <div class="space-y-2">
        `;
        for (const [provider, stats] of providerEntries) {
            html += _providerRow(provider, stats);
        }
        html += `</div></div>`;
    }

    // ── Daily Trend (last 7 entries) ──
    if (byDay.length > 0) {
        html += `
            <div class="bg-slate-800/50 border border-gray-700 rounded-lg p-4">
                <h4 class="text-sm font-semibold text-gray-300 mb-3 flex items-center gap-2">
                    <i class="fa-solid fa-calendar-days text-orange-400"></i> Daily Trend
                </h4>
                <div class="space-y-1.5">
        `;
        for (const day of byDay.slice(0, 7)) {
            html += _dayRow(day);
        }
        html += `</div></div>`;
    }

    return html;
}

// ── Helper renderers ──

function _summaryCard(label, value, icon, color) {
    const colorMap = {
        blue: 'text-blue-400 bg-blue-900/20 border-blue-700/30',
        green: 'text-green-400 bg-green-900/20 border-green-700/30',
        purple: 'text-purple-400 bg-purple-900/20 border-purple-700/30',
        yellow: 'text-yellow-400 bg-yellow-900/20 border-yellow-700/30',
        red: 'text-red-400 bg-red-900/20 border-red-700/30',
    };
    const cls = colorMap[color] || colorMap.blue;
    return `
        <div class="${cls} border rounded-lg p-3 text-center">
            <i class="fa-solid ${icon} text-lg mb-1"></i>
            <div class="text-xl font-bold text-white">${value}</div>
            <div class="text-[11px] text-gray-400 mt-0.5">${label}</div>
        </div>
    `;
}

function _tokenStat(label, count, colorClass) {
    return `
        <div>
            <div class="text-lg font-bold ${colorClass}">${_formatTokens(count)}</div>
            <div class="text-[11px] text-gray-500">${label}</div>
        </div>
    `;
}

function _cacheBar(totals) {
    const total = totals.total_input_tokens || 1;
    const cachedPct = Math.min(100, ((totals.cached_tokens || 0) / total) * 100);
    const writePct = Math.min(100, ((totals.cache_write_tokens || 0) / total) * 100);
    const uncachedPct = Math.max(0, 100 - cachedPct - writePct);

    return `
        <div class="mt-3">
            <div class="flex h-3 rounded-full overflow-hidden bg-gray-700">
                <div class="bg-green-500 transition-all" style="width: ${cachedPct}%" title="Cache Read: ${cachedPct.toFixed(1)}%"></div>
                <div class="bg-yellow-500 transition-all" style="width: ${writePct}%" title="Cache Write: ${writePct.toFixed(1)}%"></div>
                <div class="bg-slate-500 transition-all" style="width: ${uncachedPct}%" title="Uncached: ${uncachedPct.toFixed(1)}%"></div>
            </div>
            <div class="flex justify-between mt-1 text-[10px] text-gray-500">
                <span><span class="inline-block w-2 h-2 bg-green-500 rounded-full mr-1"></span>Cache Read</span>
                <span><span class="inline-block w-2 h-2 bg-yellow-500 rounded-full mr-1"></span>Cache Write</span>
                <span><span class="inline-block w-2 h-2 bg-slate-500 rounded-full mr-1"></span>Uncached</span>
            </div>
        </div>
    `;
}

function _providerRow(provider, stats) {
    const hitRate = stats.cache_hit_rate || 0;
    const hitPct = (hitRate * 100).toFixed(1);
    const barWidth = Math.min(100, hitRate * 100);
    const providerIcons = {
        anthropic: 'fa-a',
        openai: 'fa-o',
        google: 'fa-g',
        xai: 'fa-x',
        deepseek: 'fa-d',
    };
    const icon = providerIcons[provider] || 'fa-server';
    const barColor = _hitRateBarColor(hitRate);

    return `
        <div class="flex items-center gap-3 bg-slate-900/50 rounded px-3 py-2">
            <div class="w-24 flex items-center gap-2">
                <i class="fa-solid ${icon} text-xs text-gray-400 w-4 text-center"></i>
                <span class="text-sm font-medium text-gray-200 capitalize">${provider}</span>
            </div>
            <div class="flex-1">
                <div class="flex h-2 rounded-full overflow-hidden bg-gray-700">
                    <div class="${barColor} transition-all" style="width: ${barWidth}%"></div>
                </div>
            </div>
            <div class="w-14 text-right text-sm font-mono ${_hitRateTextColor(hitRate)}">${hitPct}%</div>
            <div class="w-20 text-right text-[11px] text-gray-500">${stats.request_count} req</div>
            <div class="w-20 text-right text-[11px] text-green-400">$${(stats.estimated_savings_usd || 0).toFixed(4)}</div>
        </div>
    `;
}

function _dayRow(day) {
    const hitRate = day.cache_hit_rate || 0;
    const hitPct = (hitRate * 100).toFixed(1);
    const barWidth = Math.min(100, hitRate * 100);
    const barColor = _hitRateBarColor(hitRate);

    return `
        <div class="flex items-center gap-3 text-sm">
            <div class="w-24 text-gray-400 font-mono text-xs">${day.date}</div>
            <div class="flex-1">
                <div class="flex h-1.5 rounded-full overflow-hidden bg-gray-700">
                    <div class="${barColor} transition-all" style="width: ${barWidth}%"></div>
                </div>
            </div>
            <div class="w-14 text-right font-mono ${_hitRateTextColor(hitRate)}">${hitPct}%</div>
            <div class="w-16 text-right text-[11px] text-gray-500">${day.request_count} req</div>
        </div>
    `;
}

// ── Utility ──

function _formatTokens(n) {
    if (!n || n === 0) return '0';
    if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
    if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
    return n.toLocaleString();
}

function _hitRateColor(rate) {
    if (rate >= 0.7) return 'green';
    if (rate >= 0.3) return 'yellow';
    return 'red';
}

function _hitRateBarColor(rate) {
    if (rate >= 0.7) return 'bg-green-500';
    if (rate >= 0.3) return 'bg-yellow-500';
    return 'bg-red-500';
}

function _hitRateTextColor(rate) {
    if (rate >= 0.7) return 'text-green-400';
    if (rate >= 0.3) return 'text-yellow-400';
    return 'text-red-400';
}

// ── Global exposure ──
window.renderCostDashboard = renderCostDashboard;
window._costDashboard = {
    refresh: _fetchAndRender,
};
