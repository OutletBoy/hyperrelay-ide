/*
 * Usage & cost panel for the Settings screen (settingssave D5).
 *
 * Draws into the container Settings gives it -- never into a fixed id -- and
 * reads the Rebuild engine's own prompt-cache record, GET /api/cost/cache-telemetry
 * (server/routes/cost.py). That record lives in memory, so the numbers count
 * from the moment HyperRelay last started, and the panel says so.
 * window.CostDashboard is the name settings-surfaces.js mounts.
 */
'use strict';

var TELEMETRY_URL = '/api/cost/cache-telemetry';

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function clear(node) {
    while (node.children && node.children.length) node.removeChild(node.children[0]);
    node.textContent = '';
}

function whole(n) {
    var v = Number(n) || 0;
    return Math.round(v).toLocaleString('en-US');
}

function percent(ratio) {
    var v = Number(ratio);
    if (!isFinite(v) || v < 0) v = 0;
    return Math.round(v * 100) + '%';
}

function stat(label, value, hint) {
    var cell = el('div', 'hr-cost-stat');
    cell.appendChild(el('div', 'hr-cost-stat-value', value));
    cell.appendChild(el('div', 'hr-cost-stat-label', label));
    if (hint) cell.setAttribute('title', hint);
    return cell;
}

var PRIORITY_PRICE_NOTE = 'Priority calls cost more per token than standard; '
    + 'the exact price is not checked yet.';

function callsWord(n) {
    return Number(n) === 1 ? '1 call' : whole(n) + ' calls';
}

function formatLaneLine(lanes) {
    if (!lanes || typeof lanes !== 'object') return '';
    var prio = Number(lanes.priority) || 0;
    var stdDirect = Number(lanes.standard) || 0;
    var downgraded = Number(lanes['standard (downgraded)']) || 0;
    var stdTotal = stdDirect + downgraded;
    var unknown = Number(lanes.unknown) || 0;
    var parts = [];
    if (prio > 0) {
        parts.push("Google's priority lane: " + callsWord(prio));
    }
    if (stdTotal > 0) {
        var stdPart = (parts.length ? 'standard: ' + whole(stdTotal)
            : "Google's standard lane: " + callsWord(stdTotal));
        if (downgraded > 0) {
            stdPart += ' (' + whole(downgraded)
                + ' asked for priority and were moved to standard)';
        }
        parts.push(stdPart);
    }
    if (unknown > 0) {
        parts.push(parts.length ? 'unknown: ' + whole(unknown) : 'unknown lane: ' + callsWord(unknown));
    }
    Object.keys(lanes).sort().forEach(function (k) {
        if (k === 'priority' || k === 'standard' || k === 'standard (downgraded)' || k === 'unknown') return;
        var count = Number(lanes[k]) || 0;
        if (count <= 0) return;
        parts.push(parts.length ? k + ': ' + whole(count) : k + ': ' + callsWord(count));
    });
    if (!parts.length) return '';
    return 'Served on ' + parts.join('; ') + '.';
}

function appendLaneBlock(row, modelName, lanes) {
    var line = formatLaneLine(lanes);
    if (!line) return;
    var box = el('div', 'hr-cost-lane');
    box.setAttribute('data-cost-lane', '1');
    if (modelName) box.setAttribute('data-cost-lane-model', modelName);
    if (box.style) {
        box.style.gridColumn = '1 / -1';
        box.style.fontSize = '12px';
        box.style.color = 'var(--zinc-400)';
        box.style.lineHeight = '1.45';
        box.style.overflowWrap = 'anywhere';
    }
    box.appendChild(el('div', 'hr-cost-lane-line', modelName ? (modelName + ': ' + line) : line));
    if (Number(lanes.priority) > 0) {
        var price = el('div', 'hr-cost-lane-price', PRIORITY_PRICE_NOTE);
        price.setAttribute('data-cost-lane-price', '1');
        if (price.style) price.style.marginTop = '2px';
        box.appendChild(price);
    }
    row.appendChild(box);
}

function providerRow(name, bucket) {
    var row = el('li', 'hr-cost-provider');
    row.appendChild(el('span', 'hr-cost-provider-name', name));
    row.appendChild(el('span', 'hr-cost-provider-hit',
        percent(bucket.hit_ratio) + ' from cache'));
    row.appendChild(el('span', 'hr-cost-provider-count',
        whole(bucket.record_count) + (Number(bucket.record_count) === 1 ? ' reply' : ' replies')));
    var models = bucket && bucket.by_model && typeof bucket.by_model === 'object'
        ? Object.keys(bucket.by_model).sort() : [];
    var paintedModelLane = false;
    models.forEach(function (modelId) {
        var m = bucket.by_model[modelId];
        if (m && m.lanes && Object.keys(m.lanes).length) {
            appendLaneBlock(row, modelId, m.lanes);
            paintedModelLane = true;
        }
    });
    if (!paintedModelLane && bucket && bucket.lanes && Object.keys(bucket.lanes).length) {
        appendLaneBlock(row, '', bucket.lanes);
    }
    return row;
}

function paintData(body, data) {
    var totals = data.totals || {};
    var count = Number(data.record_count) || 0;
    if (!count) {
        body.appendChild(el('p', 'hr-cost-empty',
            'No replies yet since HyperRelay started. Numbers appear after the next reply.'));
        return;
    }
    var grid = el('div', 'hr-cost-stats');
    grid.appendChild(stat('Replies counted', whole(count)));
    grid.appendChild(stat('Read from cache', percent(totals.hit_ratio),
        'Share of prompt tokens the provider served from its cache.'));
    grid.appendChild(stat('Tokens read from cache', whole(totals.cache_read_tokens)));
    grid.appendChild(stat('Tokens written to cache', whole(totals.cache_written_tokens)));
    grid.appendChild(stat('Tokens not cached', whole(totals.uncached_input_tokens)));
    body.appendChild(grid);
    var names = Object.keys(data.by_provider || {}).sort();
    if (names.length) {
        body.appendChild(el('h6', 'hr-cost-subhead', 'By provider'));
        var list = el('ul', 'hr-cost-providers');
        names.forEach(function (name) { list.appendChild(providerRow(name, data.by_provider[name])); });
        body.appendChild(list);
    }
}

async function load(body) {
    clear(body);
    body.appendChild(el('p', 'hr-cost-loading', 'Loading usage...'));
    var data = null;
    try {
        var resp = await window.fetch(TELEMETRY_URL);
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        data = await resp.json();
    } catch (_err) {
        data = null;
    }
    clear(body);
    if (!data || data.ok === false) {
        body.appendChild(el('p', 'hr-cost-error',
            'Could not load usage right now. HyperRelay may be restarting; try Refresh.'));
        return;
    }
    paintData(body, data);
}

async function render(container) {
    if (!container) return;
    clear(container);
    var panel = el('div', 'hr-cost-panel');
    panel.setAttribute('data-cost-panel', '1');
    var head = el('div', 'hr-cost-head');
    head.appendChild(el('p', 'hr-cost-scope',
        'Prompt caching, counted since HyperRelay last started.'));
    var refresh = el('button', 'hr-cost-refresh', 'Refresh');
    refresh.setAttribute('type', 'button');
    refresh.setAttribute('aria-label', 'Refresh usage numbers');
    head.appendChild(refresh);
    panel.appendChild(head);
    var body = el('div', 'hr-cost-body');
    body.setAttribute('aria-live', 'polite');
    panel.appendChild(body);
    panel.appendChild(el('p', 'hr-cost-later', 'Spending totals and limits: coming soon.'));
    container.appendChild(panel);
    refresh.addEventListener('click', function () { load(body); });
    await load(body);
}

const CostDashboard = { render: render, formatLaneLine: formatLaneLine };

if (typeof window !== 'undefined') {
    window.CostDashboard = CostDashboard;
}

export { CostDashboard, render, formatLaneLine };
