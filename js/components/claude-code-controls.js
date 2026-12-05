/**
 * claude-code-controls.js
 * T10: Slash-command toolbar for the claude_code provider.
 *
 * Renders a thin pill bar above the chat input when the active agent uses
 * provider === 'claude_code'.  Provides one-click access to the same
 * slash commands available in the Claude Code terminal:
 *   /model       – switch the underlying model
 *   /think       – toggle extended thinking
 *   /effort      – set reasoning effort level
 *   /clear       – clear session context
 *
 * Commands are inserted into #prompt-input (or sent immediately for
 * session-level commands like /clear) so the existing sendMessage()
 * path handles them — the Claude Code CLI processes them natively.
 *
 * Mount point: #claude-code-toolbar (injected into index.html above textarea).
 * Activation:  listens to window event 'activeAgentChanged' { detail: agent }.
 */

// ── State ──────────────────────────────────────────────────────────────────
let _currentAgent = null;
let _paletteOpen = false;

// Slash commands mirroring the Claude Code CLI menu (screenshot reference)
const CLAUDE_CODE_COMMANDS = [
    { cmd: '/model',  label: 'Switch model',         icon: 'fa-microchip',   submenu: [
        { value: 'claude-sonnet-4-6', label: 'Sonnet 4.6  (default)' },
        { value: 'claude-opus-4-6',   label: 'Opus 4.6    (powerful)' },
        { value: 'claude-haiku-4-5',  label: 'Haiku 4.5   (fast)' },
    ]},
    { cmd: '/think',  label: 'Toggle thinking',      icon: 'fa-brain',       submenu: null },
    { cmd: '/effort', label: 'Effort level',          icon: 'fa-gauge-high',  submenu: [
        { value: 'low',    label: 'Low    – fastest' },
        { value: 'medium', label: 'Medium – balanced' },
        { value: 'high',   label: 'High   – deepest' },
    ]},
    { cmd: '/clear',  label: 'Clear session',         icon: 'fa-trash-can',   submenu: null },
];

// ── DOM helpers ────────────────────────────────────────────────────────────

function _getToolbar() {
    return document.getElementById('claude-code-toolbar');
}

function _getInput() {
    return document.getElementById('prompt-input');
}

// ── Palette ────────────────────────────────────────────────────────────────

function _closePalette() {
    const p = document.getElementById('cc-slash-palette');
    if (p) p.remove();
    _paletteOpen = false;
}

function _openPalette() {
    _closePalette();
    _paletteOpen = true;

    const palette = document.createElement('div');
    palette.id = 'cc-slash-palette';
    palette.className = [
        'absolute bottom-full left-0 mb-2 w-64 z-50',
        'bg-[#1e1e1e] border border-purple-900/60 rounded-lg shadow-2xl overflow-hidden',
    ].join(' ');

    CLAUDE_CODE_COMMANDS.forEach(item => {
        if (item.submenu) {
            // Expandable group
            const group = document.createElement('div');
            group.className = 'border-b border-[#2a2a2a] last:border-0';

            const header = document.createElement('div');
            header.className = 'flex items-center justify-between px-3 py-2 text-xs text-gray-300 hover:bg-purple-900/20 cursor-pointer select-none';
            header.innerHTML = `<span><i class="fa-solid ${item.icon} mr-2 text-purple-400"></i>${item.label}</span><i class="fa-solid fa-chevron-right text-gray-600 text-[10px]"></i>`;

            const sub = document.createElement('div');
            sub.className = 'hidden bg-[#161616]';
            item.submenu.forEach(opt => {
                const row = document.createElement('div');
                row.className = 'px-6 py-1.5 text-xs text-gray-400 hover:text-white hover:bg-purple-900/30 cursor-pointer';
                row.textContent = opt.label;
                row.addEventListener('click', () => {
                    _insertCommand(`${item.cmd} ${opt.value}`);
                    _closePalette();
                });
                sub.appendChild(row);
            });

            header.addEventListener('click', () => {
                sub.classList.toggle('hidden');
            });

            group.appendChild(header);
            group.appendChild(sub);
            palette.appendChild(group);
        } else {
            // Direct command
            const row = document.createElement('div');
            row.className = 'flex items-center px-3 py-2 text-xs text-gray-300 hover:bg-purple-900/20 cursor-pointer border-b border-[#2a2a2a] last:border-0';
            row.innerHTML = `<i class="fa-solid ${item.icon} mr-2 text-purple-400 w-4"></i>${item.label}<span class="ml-auto text-[10px] text-gray-600 font-mono">${item.cmd}</span>`;
            row.addEventListener('click', () => {
                _insertCommand(item.cmd);
                _closePalette();
            });
            palette.appendChild(row);
        }
    });

    // Mount relative to toolbar
    const toolbar = _getToolbar();
    if (toolbar) {
        toolbar.style.position = 'relative';
        toolbar.appendChild(palette);
    }

    // Close on outside click
    setTimeout(() => {
        document.addEventListener('click', _closePalette, { once: true });
    }, 50);
}

// ── Command insertion ──────────────────────────────────────────────────────

function _insertCommand(cmd) {
    const input = _getInput();
    if (!input) return;
    input.value = cmd;
    input.focus();
    input.dispatchEvent(new Event('input', { bubbles: true }));
    // Auto-send session commands immediately
    if (cmd === '/clear') {
        if (typeof window.sendMessage === 'function') window.sendMessage();
    }
}

// ── Toolbar render ─────────────────────────────────────────────────────────

function _renderToolbar(agent) {
    const toolbar = _getToolbar();
    if (!toolbar) return;

    const modelLabel = (agent.model || 'claude_code')
        .replace('claude-', '')
        .replace(/-(\d)/g, ' $1');

    toolbar.innerHTML = `
      <div class="flex items-center gap-2 px-2 py-1 text-[11px] text-gray-400 select-none">
        <i class="fa-solid fa-terminal text-purple-400 text-[10px]"></i>
        <span class="text-purple-300 font-medium">${agent.name || 'Claude Code'}</span>
        <span class="text-gray-600">·</span>
        <span class="font-mono text-gray-500">${modelLabel}</span>
        <div class="ml-auto flex items-center gap-1">
          <button id="cc-slash-btn"
            class="flex items-center gap-1 px-2 py-0.5 rounded bg-purple-900/30 border border-purple-900/50 text-purple-300 hover:bg-purple-900/50 transition-all text-[11px]"
            title="Slash commands">
            <i class="fa-solid fa-slash text-[9px]"></i> Commands
          </button>
        </div>
      </div>`;

    document.getElementById('cc-slash-btn')?.addEventListener('click', (e) => {
        e.stopPropagation();
        if (_paletteOpen) _closePalette(); else _openPalette();
    });
}

function _showToolbar(agent) {
    _currentAgent = agent;
    const toolbar = _getToolbar();
    if (!toolbar) return;
    _renderToolbar(agent);
    toolbar.classList.remove('hidden');
}

function _hideToolbar() {
    _currentAgent = null;
    _closePalette();
    const toolbar = _getToolbar();
    if (toolbar) {
        toolbar.classList.add('hidden');
        toolbar.innerHTML = '';
    }
}

// ── Slash-command intercept on prompt-input ────────────────────────────────

function _setupSlashIntercept() {
    const input = _getInput();
    if (!input) return;

    input.addEventListener('keydown', (e) => {
        // Only intercept when active agent is claude_code
        if (!_currentAgent || _currentAgent.provider !== 'claude_code') return;
        // Open palette on '/' at start of empty input
        if (e.key === '/' && input.value === '') {
            e.preventDefault();
            input.value = '/';
            _openPalette();
        }
        // Close palette on Escape
        if (e.key === 'Escape' && _paletteOpen) {
            _closePalette();
        }
    });
}

// ── Bootstrap ──────────────────────────────────────────────────────────────

function mountClaudeCodeToolbar() {
    _setupSlashIntercept();

    // Listen for agent changes broadcast by the agent roster (initial load + setActiveAgent)
    window.addEventListener('activeAgentChanged', (e) => {
        const agent = e.detail;
        if (agent && agent.provider === 'claude_code') {
            _showToolbar(agent);
        } else {
            _hideToolbar();
        }
    });

    // Direct listener on #target-selector: handles cases where activeAgentChanged
    // doesn't fire (the __none__ sentinel selection in particular, which the
    // canonical setActiveAgent path skips since there's no agent to activate).
    const sel = document.getElementById('target-selector');
    if (sel) {
        sel.addEventListener('change', () => {
            const agentId = sel.value;
            const agent = (window._cachedAgents || []).find(a => a.id === agentId);
            if (agent && agent.provider === 'claude_code') {
                _showToolbar(agent);
            } else {
                _hideToolbar();
            }
        });
    }
}

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.mountClaudeCodeToolbar = mountClaudeCodeToolbar;
window.showClaudeCodeToolbar = _showToolbar;
window.hideClaudeCodeToolbar = _hideToolbar;

export { mountClaudeCodeToolbar };
