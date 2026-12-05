/**
 * Context Wheel Component
 * =======================
 * Displays real-time token usage as a circular progress indicator.
 * Click to open checkpoint viewer modal.
 * 
 * Phase: P0 Context Wheel
 * Author: HyperRelay Architect
 */

class ContextWheel {
    constructor(container) {
        this.container = container;
        this.tokens = 0;
        this.limit = 200000;
        this.softLimit = 40000;
        this.percentage = 0;
        this.checkpointCount = 0;
        this.currentChat = null;
        this.currentModel = null;
        this.render();
    }

    /**
     * Refresh token stats from the backend API.
     * @param {string} chatFile - Current chat filename (e.g., "default.json")
     * @param {string} model - Current model identifier
     */
    async refresh(chatFile, model) {
        this.currentChat = chatFile;
        this.currentModel = model || 'claude-haiku-4-5-20251001';

        try {
            const res = await fetch('/api/context/stats', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ chat: chatFile, model: this.currentModel })
            });
            if (!res.ok) throw new Error(`API returned ${res.status}`);

            const data = await res.json();
            this.tokens = data.tokens || 0;
            this.effectiveTokens = data.effective_tokens || data.tokens;
            this.hasManifest = data.has_manifest || false;
            this.limit = data.limit || 200000;
            this.softLimit = data.soft_limit || 40000;
            this.percentage = data.percentage || 0;
            this.checkpointCount = data.checkpoint_count || 0;
            this.messagesSinceCheckpoint = data.messages_since_checkpoint || 0;
            this.rawPercentage = data.raw_percentage || 0;
            this.components = data.components || null;
            this.baselineOverhead = data.baseline_overhead || 0;
            // T1.6 RC4: Backend-enforced minimum soft_token_limit
            this.dynamicMin = data.dynamic_min || 10000;
            // T1.6 UX: Post-checkpoint clarity fields
            this.chatHistoryRaw = data.chat_history_raw || 0;
            this.recentMessagesTokens = data.recent_messages_tokens || 0;
            this.manifestTokens = data.manifest_tokens || 0;

            this.updateWheel();
        } catch (error) {
            console.error('📊 [ContextWheel] Failed to refresh:', error);
        }
    }

    /**
     * Fetch AI preview data (manifest + recent messages)
     */
    async fetchAIPreview() {
        try {
            const res = await fetch('/api/context/ai-preview', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ chat: this.currentChat })
            });
            if (!res.ok) throw new Error(`API returned ${res.status}`);
            return await res.json();
        } catch (error) {
            console.error('📊 [ContextWheel] Failed to fetch AI preview:', error);
            return { manifest: null, recent_messages: [], total_messages: 0 };
        }
    }

    /**
     * Update the wheel visual based on current stats.
     *
     * CW-4: The ring fill and color use this.percentage — the backend-computed
     * effective_tokens / soft_limit ratio.  This is the exact value the backend
     * uses to decide when to trigger compaction, so the ring hits 100% at the
     * same moment compaction fires.
     *
     * getChatPercentage() (chat-only ratio) is kept for the modal breakdown
     * where it shows "Chat Budget Used" — a distinct, user-facing concept.
     */
    updateWheel() {
        // CW-4: ring tracks the trigger threshold, not the chat-only budget.
        const triggerPct = this.percentage || 0;
        const chatPct = this.getChatPercentage();
        const wheel = this.container.querySelector('.context-wheel-ring');
        const text = this.container.querySelector('.context-text');
        const badge = this.container.querySelector('.checkpoint-badge');

        if (wheel) {
            const color = this.getColor(triggerPct);
            wheel.style.background = `conic-gradient(${color} ${triggerPct}%, #333 ${triggerPct}%)`;
        }

        if (text) {
            if (this.hasManifest && this.checkpointCount > 0) {
                text.textContent = `${triggerPct.toFixed(0)}% (${this.formatTokens(this.getChatTokens())} / ${this.formatTokens(this.getChatBudget())}) · 📌 ${this.messagesSinceCheckpoint} msgs`;
            } else {
                text.textContent = `${triggerPct.toFixed(0)}% (${this.formatTokens(this.getChatTokens())} / ${this.formatTokens(this.getChatBudget())})`;
            }
            text.style.color = this.getColor(triggerPct);
        }

        if (badge) {
            badge.textContent = this.checkpointCount;
            badge.style.display = this.checkpointCount > 0 ? 'flex' : 'none';
        }

        const wrapper = this.container.querySelector('.context-wheel-container');
        if (wrapper) {
            const modelDisplay = this.currentModel || 'unknown';
            if (this.hasManifest && this.checkpointCount > 0) {
                const lines = [
                    `Total context: ${triggerPct.toFixed(0)}% of ${this.formatTokens(this.softLimit)} limit — ${modelDisplay}`,
                    `Chat budget: ${chatPct.toFixed(0)}% (${this.formatTokens(this.getChatTokens())} / ${this.formatTokens(this.getChatBudget())})`,
                    `📌 ${this.checkpointCount} checkpoint${this.checkpointCount > 1 ? 's' : ''} · ${this.messagesSinceCheckpoint} messages since last`,
                    `LLM sees: ${this.formatTokens(this.manifestTokens)} summary + ${this.formatTokens(this.recentMessagesTokens)} recent`,
                    `Full history: ${this.formatTokens(this.chatHistoryRaw)} (compressed to ${this.formatTokens(this.manifestTokens)})`,
                    `Click to view checkpoints`,
                ];
                wrapper.title = lines.join('\n');
            } else {
                wrapper.title = `Total context: ${triggerPct.toFixed(0)}% of ${this.formatTokens(this.softLimit)} limit — ${modelDisplay}\nChat: ${this.formatTokens(this.getChatTokens())} / ${this.formatTokens(this.getChatBudget())} (${chatPct.toFixed(0)}%)\nClick to view checkpoints`;
            }
        }
    }

    /**
     * Get color based on percentage (green → yellow → red).
     */
    getColor(pct) {
        if (pct > 85) return '#ff4444';  // Red (critical)
        if (pct > 50) return '#ffaa00';  // Yellow (warning)
        return '#44ff44';                 // Green (safe)
    }

    /**
     * T1.2: Render per-component token breakdown HTML for the modal.
     */
    renderBreakdown() {
        if (!this.components) return '';
        const labels = {
            chat_history: this.hasManifest ? '💬 Chat (recent)' : '💬 Chat History',
            system_prompt_base: '🏗️ System Prompt',
            rules: '📏 Rules',
            workflows: '📋 Workflows',
            memory: '🧠 Memory',
            learning: '📚 Learning',
            soul: '👤 SOUL',
            skills: '🧩 Skills',
            tools: '🔧 Built-in Tools',
            mcp_tools: '🔌 MCP Tools',
            roles: '🎭 Roles',
            manifest: '📜 Manifest',
        };
        const total = this.effectiveTokens || 1;
        const rows = Object.entries(this.components)
            .filter(([, v]) => v > 0)
            .sort((a, b) => b[1] - a[1])
            .map(([key, tokens]) => {
                const pct = ((tokens / total) * 100).toFixed(0);
                const label = labels[key] || key;
                const barW = Math.max(2, Math.min(100, (tokens / total) * 100));
                return `<div style="display:flex;align-items:center;gap:8px;margin-bottom:4px;">
                    <span style="width:130px;font-size:11px;color:#aaa;flex-shrink:0;">${label}</span>
                    <div style="flex:1;height:10px;background:#222;border-radius:4px;overflow:hidden;">
                        <div style="width:${barW}%;height:100%;background:${this.getColor(this.getChatPercentage())};border-radius:4px;transition:width 0.3s;"></div>
                    </div>
                    <span style="width:60px;text-align:right;font-size:11px;color:#888;flex-shrink:0;">${this.formatTokens(tokens)}</span>
                    <span style="width:30px;text-align:right;font-size:10px;color:#666;flex-shrink:0;">${pct}%</span>
                </div>`;
            }).join('');
        // T1.6 UX: Post-checkpoint visibility callout
        const visibilitySection = (this.hasManifest && this.checkpointCount > 0) ? `
                <div style="margin-top:10px;padding:10px;background:rgba(168,85,247,0.08);border:1px solid rgba(168,85,247,0.25);border-radius:6px;">
                    <div style="font-size:11px;color:#c084fc;font-weight:600;margin-bottom:6px;">📌 LLM Visibility (post-checkpoint)</div>
                    <div style="display:flex;justify-content:space-between;font-size:10px;color:#aaa;margin-bottom:3px;">
                        <span>Summary of earlier conversation</span>
                        <span style="color:#a78bfa;">${this.formatTokens(this.manifestTokens)}</span>
                    </div>
                    <div style="display:flex;justify-content:space-between;font-size:10px;color:#aaa;margin-bottom:3px;">
                        <span>Recent messages (${this.messagesSinceCheckpoint} msgs, fully visible)</span>
                        <span style="color:#a78bfa;">${this.formatTokens(this.recentMessagesTokens)}</span>
                    </div>
                    <div style="display:flex;justify-content:space-between;font-size:10px;color:#666;margin-top:4px;padding-top:4px;border-top:1px solid rgba(168,85,247,0.15);">
                        <span>Full raw history (compressed into summary above)</span>
                        <span>${this.formatTokens(this.chatHistoryRaw)}</span>
                    </div>
                </div>` : '';

        return `
            <div style="margin-top:14px;padding:14px;background:#111827;border-radius:8px;border:1px solid #333;">
                <h4 style="margin:0 0 10px 0;font-size:12px;color:#a855f7;font-weight:600;">📊 Context Breakdown</h4>
                ${rows}
                <div style="margin-top:8px;padding-top:8px;border-top:1px solid #333;display:flex;justify-content:space-between;font-size:11px;">
                    <span style="color:#aaa;">Chat${this.hasManifest ? ' (visible to LLM)' : ''}</span>
                    <span style="color:#a78bfa;font-weight:600;">${this.formatTokens(this.getChatTokens())} / ${this.formatTokens(this.getChatBudget())} (${this.getChatPercentage().toFixed(0)}%)</span>
                </div>
                <div style="margin-top:4px;display:flex;justify-content:space-between;font-size:10px;">
                    <span style="color:#666;">System overhead</span>
                    <span style="color:#666;">${this.formatTokens(this.baselineOverhead)} (not summarized)</span>
                </div>
                ${visibilitySection}
                <div style="margin-top:6px;padding-top:6px;border-top:1px solid #333;display:flex;justify-content:space-between;align-items:center;font-size:11px;">
                    <span style="color:#ccc;font-weight:500;">Total Prompted Tokens <span title="The total tokens sent to the active LLM each turn (chat + system overhead). Set the chat budget to stay under the lowest active LLM's max input tokens — especially in Handoff mode, where multiple models share the same context." style="cursor:help;color:#a78bfa;font-size:10px;">ℹ</span></span>
                    <span style="color:#e2e8f0;font-weight:700;">${this.formatTokens(this.effectiveTokens || 0)} / ${this.formatTokens(this.softLimit || 0)}</span>
                </div>
            </div>`;
    }

    /**
     * T1.5 Sprint 4: Render a WCAG-accessible stacked progress bar.
     * Shows per-component token usage as colored segments with pattern fills,
     * tooltips, and aria-labels for WCAG 2.1 AA compliance.
     */
    renderStackedBar() {
        if (!this.components) return '';
        const total = this.effectiveTokens || 1;

        // Component colors and patterns (distinguishable without color alone)
        // H6 Fix: Each segment has a unique CSS pattern for WCAG 2.1 AA
        // (color-blind users can distinguish segments by pattern alone)
        const segments = [
            { key: 'manifest',           label: 'Manifest',     color: '#a78bfa', pattern: 'solid' },
            { key: 'chat_history',       label: 'Chat',         color: '#60a5fa', pattern: 'diagonal' },
            { key: 'system_prompt_base', label: 'System',       color: '#34d399', pattern: 'dots' },
            { key: 'skills',             label: 'Skills',       color: '#f59e0b', pattern: 'cross' },
            { key: 'tools',              label: 'Tools',        color: '#f472b6', pattern: 'horizontal' },
            { key: 'mcp_tools',          label: 'MCP',          color: '#fb923c', pattern: 'vertical' },
            { key: 'memory',             label: 'Memory',       color: '#2dd4bf', pattern: 'diagonal-rev' },
            { key: 'learning',           label: 'Learning',     color: '#818cf8', pattern: 'dots-lg' },
            { key: 'rules',              label: 'Rules',        color: '#c084fc', pattern: 'horizontal' },
            { key: 'workflows',          label: 'Workflows',    color: '#67e8f9', pattern: 'diagonal' },
            { key: 'soul',               label: 'SOUL',         color: '#fbbf24', pattern: 'cross' },
            { key: 'roles',              label: 'Roles',        color: '#9ca3af', pattern: 'dots' },
        ];

        const activeSegments = segments
            .map(s => ({ ...s, tokens: this.components[s.key] || 0 }))
            .filter(s => s.tokens > 0);

        const barSegments = activeSegments.map(s => {
            const pct = Math.max(0.5, (s.tokens / total) * 100);
            const patternCSS = this._getPatternCSS(s.pattern, s.color);
            return `<div
                role="img"
                aria-label="${s.label}: ${this.formatTokens(s.tokens)} tokens (${((s.tokens / total) * 100).toFixed(1)}%)"
                title="${s.label}: ${this.formatTokens(s.tokens)} (${((s.tokens / total) * 100).toFixed(1)}%)"
                style="width:${pct}%;height:100%;${patternCSS}transition:width 0.3s;cursor:help;"
            ></div>`;
        }).join('');

        const legend = activeSegments.map(s => {
            return `<span style="display:inline-flex;align-items:center;gap:3px;font-size:10px;color:#aaa;">
                <span style="width:8px;height:8px;border-radius:2px;background:${s.color};flex-shrink:0;"></span>
                ${s.label}
            </span>`;
        }).join(' ');

        // Model info
        const modelName = this.currentModel || 'unknown';
        const modelLimit = this.limit || 0;

        return `
            <div style="margin-top:14px;padding:14px;background:#111827;border-radius:8px;border:1px solid #333;">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
                    <h4 style="margin:0;font-size:12px;color:#a855f7;font-weight:600;">📊 Context Usage</h4>
                    <span style="font-size:10px;color:#666;" title="Model context window limit">${modelName} (${this.formatTokens(modelLimit)} limit)</span>
                </div>
                <div
                    role="progressbar"
                    aria-label="Context usage: ${this.formatTokens(this.effectiveTokens)} of ${this.formatTokens(this.softLimit)} tokens"
                    aria-valuenow="${this.effectiveTokens}"
                    aria-valuemin="0"
                    aria-valuemax="${this.softLimit}"
                    style="height:14px;background:#1f2937;border-radius:7px;overflow:hidden;display:flex;"
                >${barSegments}</div>
                <div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:6px 10px;">${legend}</div>
                <div style="margin-top:8px;display:flex;justify-content:space-between;font-size:11px;">
                    <span style="color:#ccc;font-weight:500;">Effective Tokens</span>
                    <span style="color:#e2e8f0;font-weight:700;">${this.formatTokens(this.effectiveTokens || 0)} / ${this.formatTokens(this.softLimit || 0)}</span>
                </div>
            </div>`;
    }

    /**
     * H6 Fix: WCAG 2.1 AA pattern overlay CSS for stacked bar segments.
     * Returns CSS background property that layers a pattern on top of the color.
     * Patterns are distinguishable without relying on color alone.
     */
    _getPatternCSS(pattern, color) {
        const overlay = 'rgba(255,255,255,0.25)';
        const transparent = 'transparent';
        switch (pattern) {
            case 'diagonal':
                return `background:repeating-linear-gradient(45deg,${color},${color} 3px,${overlay} 3px,${overlay} 5px);`;
            case 'diagonal-rev':
                return `background:repeating-linear-gradient(-45deg,${color},${color} 3px,${overlay} 3px,${overlay} 5px);`;
            case 'dots':
                return `background:${color};background-image:radial-gradient(circle,${overlay} 1px,${transparent} 1px);background-size:4px 4px;`;
            case 'dots-lg':
                return `background:${color};background-image:radial-gradient(circle,${overlay} 2px,${transparent} 2px);background-size:6px 6px;`;
            case 'cross':
                return `background:${color};background-image:` +
                    `repeating-linear-gradient(0deg,${overlay},${overlay} 1px,${transparent} 1px,${transparent} 5px),` +
                    `repeating-linear-gradient(90deg,${overlay},${overlay} 1px,${transparent} 1px,${transparent} 5px);`;
            case 'horizontal':
                return `background:repeating-linear-gradient(0deg,${color},${color} 2px,${overlay} 2px,${overlay} 4px);`;
            case 'vertical':
                return `background:repeating-linear-gradient(90deg,${color},${color} 2px,${overlay} 2px,${overlay} 4px);`;
            case 'solid':
            default:
                return `background:${color};`;
        }
    }

    /**
     * Minimum chat budget for the slider.
     * The LLM's post-checkpoint recent window is 3K-10K tokens depending on
     * model. If the chat budget is smaller than that window, every checkpoint
     * is useless — the LLM sees the entire chat in its recent window anyway.
     * 15K ensures meaningful compression for ALL models (even Gemini's 10K
     * recent window leaves ~5K of actual savings per checkpoint).
     */
    _getSliderMin() {
        // CW-5: Use the backend-enforced dynamic minimum so the slider floor
        // matches what the trigger actually honours.  Falls back to 15K if
        // dynamicMin hasn't been fetched yet (before first refresh).
        return Math.max(15000, this.dynamicMin || 15000);
    }

    /**
     * H6 Fix: Dynamic slider max based on model context limit.
     * Returns usable chat budget ceiling = (model_limit - overhead) * 0.9
     * Falls back to 200K if model limit is unknown.
     */
    _getSliderMax() {
        const modelLimit = this.limit || 200000;
        const overhead = this.baselineOverhead || 12000;
        const usable = Math.floor((modelLimit - overhead) * 0.9);
        // Round to nearest 5K for clean slider steps, floor at 20K
        const rounded = Math.max(20000, Math.floor(usable / 5000) * 5000);
        return rounded;
    }

    /**
     * Chat budget = soft limit minus baseline overhead.
     * This is the number of chat tokens available before auto-summarization —
     * the metric users care about. System overhead is excluded.
     */
    getChatBudget() {
        return Math.max(0, (this.softLimit || 0) - (this.baselineOverhead || 0));
    }

    /**
     * Chat tokens = what the LLM actually sees as chat context.
     * T1.6 UX: When checkpoints exist, returns manifest + recent messages
     * (the effective chat). Without checkpoints, returns raw chat_history.
     */
    getChatTokens() {
        // Post-checkpoint: LLM sees summary + recent messages only
        if (this.hasManifest && (this.manifestTokens > 0 || this.recentMessagesTokens > 0)) {
            return (this.manifestTokens || 0) + (this.recentMessagesTokens || 0);
        }
        if (this.components?.chat_history != null) {
            return this.components.chat_history;
        }
        return Math.max(0, (this.effectiveTokens || 0) - (this.baselineOverhead || 0));
    }

    /**
     * Chat usage percentage (chat tokens vs chat budget).
     */
    getChatPercentage() {
        const budget = this.getChatBudget();
        return budget > 0 ? Math.min(100, (this.getChatTokens() / budget) * 100) : 0;
    }

    /**
     * Format token count for display (e.g., 40000 → "40K").
     */
    formatTokens(tokens) {
        if (tokens >= 1000000) return (tokens / 1000000).toFixed(1) + 'M';
        if (tokens >= 1000) return (tokens / 1000).toFixed(0) + 'K';
        return tokens.toString();
    }

    /**
     * Render the wheel HTML structure.
     */
    render() {
        this.container.innerHTML = `
            <div class="context-wheel-container" title="Click to view checkpoints">
                <div class="context-wheel">
                    <div class="context-wheel-ring"></div>
                    <div class="context-wheel-inner">
                        <span class="context-icon">📊</span>
                    </div>
                    <div class="checkpoint-badge" style="display: none;">0</div>
                </div>
                <span class="context-text">-- context used</span>
            </div>
        `;

        // Add click handler to open checkpoint modal
        this.container.querySelector('.context-wheel-container').addEventListener('click',
            () => this.openCheckpointModal());
    }

    /**
     * Open the checkpoint viewer modal.
     */
    async openCheckpointModal() {
        // CRITICAL: Get FRESH chat from global variable - fixes stale data on chat switch
        const freshChat = window.currentChat || this.currentChat || 'default.json';
        this.currentChat = freshChat;  // Sync our internal state

        // Fetch AI preview first
        const aiPreview = await this.fetchAIPreview();

        try {
            const res = await fetch('/api/checkpoints/list', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ chat: freshChat })
            });
            if (!res.ok) throw new Error(`API returned ${res.status}`);
            const checkpoints = await res.json();

            // Create modal element
            const modal = document.createElement('div');
            modal.className = 'checkpoint-modal';
            modal.innerHTML = `
                <div class="checkpoint-modal-overlay"></div>
                <div class="checkpoint-modal-content" style="max-height: 80vh; overflow-y: auto;">
                    <div class="checkpoint-modal-header">
                        <h2>🏛️ Conversation Checkpoints</h2>
                        <div class="header-actions" style="display: flex; gap: 8px; align-items: center;">
                            <button id="btn-refresh-wheel" title="Refresh context data" style="padding: 6px 12px; background: linear-gradient(135deg, #10b981, #059669); border: none; border-radius: 6px; color: white; cursor: pointer; font-size: 11px; font-weight: 500; display: flex; align-items: center; gap: 4px;">
                                <span>🔄</span> Refresh
                            </button>
                            <button id="btn-change-prompt" title="Manage SRE Prompts" style="padding: 6px 12px; background: linear-gradient(135deg, #8b5cf6, #6366f1); border: none; border-radius: 6px; color: white; cursor: pointer; font-size: 11px; font-weight: 500; display: flex; align-items: center; gap: 4px;">
                                <span>📝</span> Change Prompt
                            </button>
                            <button class="summarize-now-btn" title="Compress current context">⚡ Summarize Now</button>
                            <button class="close-modal">✕</button>
                        </div>
                    </div>
                    
                    <div class="checkpoint-stats">
                        <div class="stat-item">
                            <span class="stat-value" style="color: #a78bfa;">${this.formatTokens(this.getChatTokens())}</span>
                            <span class="stat-label">Chat Used</span>
                        </div>
                        <div class="stat-item">
                            <span class="stat-value">${this.getChatPercentage().toFixed(0)}%</span>
                            <span class="stat-label">Chat Usage</span>
                        </div>
                        <div class="stat-item">
                            <span class="stat-value" style="color: #34d399;">${this.formatTokens(this.getChatBudget())}</span>
                            <span class="stat-label">Chat Budget</span>
                        </div>
                        <div class="stat-item">
                            <span class="stat-value">${this.checkpointCount}</span>
                            <span class="stat-label">Checkpoints</span>
                        </div>
                    </div>
                    
                    <!-- Chat usage progress bar -->
                    <div style="margin-top: 12px; padding: 12px 14px; background: #111827; border: 1px solid #333; border-radius: 8px;">
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                            <span style="font-size: 11px; color: #aaa; font-weight: 500;">Chat Context</span>
                            <span id="chat-context-value" style="font-size: 11px; color: #e2e8f0; font-weight: 600;">${this.formatTokens(this.getChatTokens())} / ${this.formatTokens(this.getChatBudget())}</span>
                        </div>
                        <div style="height: 10px; background: #1f2937; border-radius: 5px; overflow: hidden;">
                            <div id="chat-progress-fill" style="width: ${Math.min(100, this.getChatPercentage())}%; height: 100%; background: linear-gradient(90deg, #8b5cf6, #a78bfa); border-radius: 5px; transition: width 0.3s;"></div>
                        </div>
                        <div style="display: flex; justify-content: space-between; margin-top: 4px; font-size: 10px; color: #666;">
                            <span>${this.messagesSinceCheckpoint} messages since checkpoint</span>
                            <span id="chat-summarize-at">Summarizes at ${this.formatTokens(this.getChatBudget())}</span>
                        </div>
                    </div>

                    <!-- Chat budget slider -->
                    <div class="soft-limit-control" style="margin-top: 14px; padding: 12px 14px; background: rgba(255,255,255,0.03); border: 1px solid #333; border-radius: 8px;">
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                            <span style="font-size: 11px; color: #aaa; font-weight: 500;">Compaction Threshold <span title="When the chat exceeds this budget, older messages are automatically compressed into a checkpoint summary. This is NOT a hard cutoff — the full conversation is preserved in the summary." style="cursor:help;color:#a78bfa;font-size:10px;">ℹ</span></span>
                            <span id="soft-limit-value" style="font-size: 13px; color: #a78bfa; font-weight: 700; font-variant-numeric: tabular-nums;">${this.formatTokens(Math.max(this.getChatBudget(), this._getSliderMin()))}</span>
                        </div>
                        <input type="range" id="soft-limit-slider"
                            min="${this._getSliderMin()}" max="${this._getSliderMax()}" step="5000"
                            value="${Math.max(this.getChatBudget(), this._getSliderMin())}"
                            style="width: 100%; height: 4px; -webkit-appearance: none; appearance: none; background: linear-gradient(to right, #10b981 0%, #f59e0b 50%, #ef4444 100%); border-radius: 2px; outline: none; cursor: pointer;"
                        />
                        <div style="display: flex; justify-content: space-between; margin-top: 4px;">
                            <span style="font-size: 9px; color: #666;">${this.formatTokens(this._getSliderMin())}</span>
                            <span style="font-size: 9px; color: #555;">tokens of chat</span>
                            <span style="font-size: 9px; color: #666;">${this.formatTokens(this._getSliderMax())}</span>
                        </div>
                        <div style="margin-top: 6px; font-size: 9px; color: #555; text-align: center;">
                            System overhead (~${this.formatTokens(this.baselineOverhead)}) is excluded &mdash; only the conversation counts
                        </div>
                    </div>
                    ${this.renderStackedBar()}
                    ${this.renderBreakdown()}
                    <div class="checkpoint-list">
                        ${checkpoints.length > 0 ? checkpoints.map(cp => `
                            <div class="checkpoint-item" data-num="${cp.checkpoint_number}" style="position: relative;">
                                <div class="cp-header">
                                    <span class="cp-num">📌 Checkpoint ${cp.checkpoint_number}</span>
                                    <span class="cp-time">${this.formatTimestamp(cp.timestamp)}</span>
                                </div>
                                <span class="cp-msgs">${cp.message_count} messages archived</span>
                                <span class="cp-goal">${cp.goal || 'No goal recorded'}</span>
                                <div class="cp-actions" style="margin-top: 8px; display: flex; gap: 8px;">
                                    <button class="edit-checkpoint-btn" data-num="${cp.checkpoint_number}" 
                                        style="padding: 4px 10px; background: #2d2d3a; border: 1px solid #444; border-radius: 4px; color: #a855f7; cursor: pointer; font-size: 11px;">
                                        ✏️ Edit
                                    </button>
                                    <button class="resummarize-checkpoint-btn" data-num="${cp.checkpoint_number}" 
                                        style="padding: 4px 10px; background: #2d2d3a; border: 1px solid #444; border-radius: 4px; color: #60a5fa; cursor: pointer; font-size: 11px;">
                                        🔄 Re-summarize
                                    </button>
                                </div>
                            </div>
                        `).join('') : `
                            <div class="checkpoint-empty">
                                <span class="empty-icon">📭</span>
                                <span class="empty-text">No checkpoints yet</span>
                                <span class="empty-hint">Checkpoints are created when chat reaches ${this.formatTokens(this.getChatBudget())} tokens</span>
                            </div>
                        `}
                    </div>
                    
                    <!-- AI Preview Section (moved to bottom) -->
                    <div class="ai-preview-section" style="margin-top: 20px; padding: 15px; background: #1a1a2e; border-radius: 8px; border: 1px solid #333;">
                        <h3 style="margin: 0 0 10px 0; color: #a855f7;">📋 What AI Will See</h3>
                        
                        ${aiPreview.manifest ? `
                        <div style="margin-bottom: 15px;">
                            <h4 style="margin: 0 0 5px 0; color: #888; font-size: 12px;">📜 MANIFEST (Summary)</h4>
                            <div style="background: #0d0d1a; padding: 10px; border-radius: 4px; font-family: monospace; font-size: 11px; max-height: 150px; overflow-y: auto; white-space: pre-wrap; color: #ddd;">
${this.escapeHtml(aiPreview.manifest.substring(0, 1000))}${aiPreview.manifest.length > 1000 ? '...' : ''}
                            </div>
                        </div>
                        ` : '<p style="color: #666; font-style: italic;">No manifest yet (no checkpoints created)</p>'}
                        
                        <div>
                            <h4 style="margin: 0 0 5px 0; color: #888; font-size: 12px;">💬 RECENT MESSAGES (${aiPreview.recent_messages.length} of ${aiPreview.total_messages})</h4>
                            <div style="background: #0d0d1a; padding: 10px; border-radius: 4px; max-height: 120px; overflow-y: auto;">
                                ${aiPreview.recent_messages.map((msg, i) => {
                // Safely extract text content (handles both string and object formats)
                let content = msg.content || msg.message || '';
                if (typeof content === 'object') {
                    content = JSON.stringify(content).substring(0, 100);
                } else if (typeof content === 'string') {
                    content = content.substring(0, 100);
                } else {
                    content = String(content).substring(0, 100);
                }
                return `
                                    <div style="margin-bottom: 6px; font-size: 11px;">
                                        <span style="color: ${msg.role === 'user' ? '#60a5fa' : '#34d399'};">[${msg.role}]</span>
                                        <span style="color: #999;">${this.escapeHtml(content)}${content.length >= 100 ? '...' : ''}</span>
                                    </div>
                                `}).join('')}
                            </div>
                        </div>
                    </div>
                </div>
            `;

            document.body.appendChild(modal);

            // Add "Change Prompt" button handler
            const changePromptBtn = modal.querySelector('#btn-change-prompt');
            if (changePromptBtn) {
                changePromptBtn.addEventListener('click', () => this.openPromptEditorModal());
            }

            // Add "Refresh" button handler
            const refreshBtn = modal.querySelector('#btn-refresh-wheel');
            if (refreshBtn) {
                refreshBtn.addEventListener('click', async () => {
                    refreshBtn.innerHTML = '<span>⏳</span> Loading...';
                    refreshBtn.disabled = true;

                    // Get FRESH chat from global variable
                    const freshChat = window.currentChat || this.currentChat || 'default.json';

                    // Refresh from backend with fresh chat
                    await this.refresh(freshChat);
                    if (typeof refreshContextWheel === 'function') refreshContextWheel(true);

                    // Close and reopen modal with fresh data
                    modal.remove();
                    this.openCheckpointModal();
                });
            }

            // Add event listeners
            modal.querySelector('.checkpoint-modal-overlay').addEventListener('click', () => modal.remove());
            modal.querySelector('.close-modal').addEventListener('click', () => modal.remove());

            // Add click handlers to checkpoint items
            modal.querySelectorAll('.checkpoint-item').forEach(item => {
                // Only trigger view if clicking the header or body, not the actions
                item.addEventListener('click', (e) => {
                    if (!e.target.closest('.cp-actions')) {
                        this.viewCheckpoint(item.dataset.num, modal);
                    }
                });
            });

            // Add edit and re-summarize button listeners
            setTimeout(() => {
                document.querySelectorAll('.edit-checkpoint-btn').forEach(btn => {
                    btn.addEventListener('click', (e) => {
                        e.stopPropagation();
                        const num = parseInt(btn.getAttribute('data-num'));
                        this.editCheckpoint(num);
                    });
                });
                document.querySelectorAll('.resummarize-checkpoint-btn').forEach(btn => {
                    btn.addEventListener('click', (e) => {
                        e.stopPropagation();
                        const num = parseInt(btn.getAttribute('data-num'));
                        this.resummmarizeCheckpoint(num);
                    });
                });
            }, 100);

            // T1.2: Chat budget slider — debounced save + live recalc
            const sliderEl = modal.querySelector('#soft-limit-slider');
            const sliderValueEl = modal.querySelector('#soft-limit-value');
            if (sliderEl && sliderValueEl) {
                let _sliderSaveTimer = null;
                const wheel = this;

                sliderEl.addEventListener('input', () => {
                    const newChatBudget = parseInt(sliderEl.value, 10);
                    const newSoftLimit = newChatBudget + (wheel.baselineOverhead || 0);
                    sliderValueEl.textContent = wheel.formatTokens(newChatBudget);

                    // Live percentage recalculation (chat tokens vs new chat budget)
                    const chatTokens = wheel.getChatTokens();
                    const newPct = newChatBudget > 0 ? Math.min(100, (chatTokens / newChatBudget) * 100) : 0;

                    // Update "Chat Budget" stat (3rd stat item)
                    const budgetStatEl = modal.querySelectorAll('.checkpoint-stats .stat-item')[2];
                    if (budgetStatEl) {
                        const valSpan = budgetStatEl.querySelector('.stat-value');
                        if (valSpan) valSpan.textContent = wheel.formatTokens(newChatBudget);
                    }
                    // Update "Chat Usage" percentage stat (2nd stat item)
                    const pctStatEl = modal.querySelectorAll('.checkpoint-stats .stat-item')[1];
                    if (pctStatEl) {
                        const pctSpan = pctStatEl.querySelector('.stat-value');
                        if (pctSpan) pctSpan.textContent = newPct.toFixed(0) + '%';
                    }

                    // Update progress bar text, fill width, and "Summarizes at"
                    const contextValueEl = modal.querySelector('#chat-context-value');
                    if (contextValueEl) contextValueEl.textContent = `${wheel.formatTokens(chatTokens)} / ${wheel.formatTokens(newChatBudget)}`;
                    const progressFillEl = modal.querySelector('#chat-progress-fill');
                    if (progressFillEl) progressFillEl.style.width = `${Math.min(100, newPct)}%`;
                    const summarizeAtEl = modal.querySelector('#chat-summarize-at');
                    if (summarizeAtEl) summarizeAtEl.textContent = `Summarizes at ${wheel.formatTokens(newChatBudget)}`;

                    // Debounced save (500ms after last interaction)
                    clearTimeout(_sliderSaveTimer);
                    _sliderSaveTimer = setTimeout(
                        () => wheel.saveChatBudget(newSoftLimit, newChatBudget), 500);
                });
            }

            // Add Summarize Now handler
            const summarizeBtn = modal.querySelector('.summarize-now-btn');
            if (summarizeBtn) {
                summarizeBtn.addEventListener('click', async () => {
                    // Confirmation dialog
                    const confirmed = confirm(
                        `Summarize Now?\n\n` +
                        `Chat: ${this.formatTokens(this.getChatTokens())} / ${this.formatTokens(this.getChatBudget())} tokens\n` +
                        `This compresses the chat history into a checkpoint.\n\n` +
                        `⚠️ This action cannot be undone.`
                    );

                    if (!confirmed) return;

                    // Show loading state
                    summarizeBtn.disabled = true;
                    summarizeBtn.textContent = '⏳ Summarizing...';

                    try {
                        const res = await fetch('/api/context/summarize_now', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ chat: this.currentChat || 'default.json' })
                        });

                        if (!res.ok) {
                            const errorData = await res.json().catch(() => ({}));
                            throw new Error(errorData.error || `API returned ${res.status}`);
                        }
                        const result = await res.json();

                        if (result.success) {
                            // Show success message
                            if (typeof showToast === 'function') {
                                showToast(`✅ Created Checkpoint #${result.checkpoint_number} - Saved ~${this.formatTokens(result.tokens_saved)} tokens`, 'success');
                            }

                            // Refresh the wheel and reopen modal
                            await this.refresh(this.currentChat, this.currentModel);
                            if (typeof refreshContextWheel === 'function') refreshContextWheel(true);
                            modal.remove();
                            this.openCheckpointModal();
                        } else {
                            throw new Error(result.error || 'Unknown error');
                        }
                    } catch (error) {
                        console.error('📊 [ContextWheel] Summarize failed:', error);
                        summarizeBtn.disabled = false;
                        summarizeBtn.textContent = '⚡ Summarize Now';
                        if (typeof showToast === 'function') {
                            showToast(`❌ Summarization failed: ${error.message}`, 'error');
                        }
                    }
                });
            }

            // Add escape key listener
            const escHandler = (e) => {
                if (e.key === 'Escape') {
                    modal.remove();
                    document.removeEventListener('keydown', escHandler);
                }
            };
            document.addEventListener('keydown', escHandler);

        } catch (error) {
            console.error('📊 [ContextWheel] Failed to load checkpoints:', error);
            // Show toast if available
            if (typeof showToast === 'function') {
                showToast('Failed to load checkpoints', 'error');
            }
        }
    }

    /**
     * View a specific checkpoint's content.
     */
    async viewCheckpoint(checkpointNum, parentModal) {
        try {
            const res = await fetch('/api/checkpoints/get', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    checkpoint: checkpointNum,
                    chat: this.currentChat || 'default.json'
                })
            });
            if (!res.ok) throw new Error(`API returned ${res.status}`);
            const checkpoint = await res.json();

            // Update modal content to show checkpoint details
            const content = parentModal.querySelector('.checkpoint-modal-content');
            content.innerHTML = `
                <div class="checkpoint-modal-header">
                    <button class="back-btn">← Back</button>
                    <h2>📌 Checkpoint ${checkpointNum}</h2>
                    <button class="close-modal">✕</button>
                </div>
                <div class="checkpoint-detail">
                    <div class="detail-section">
                        <h3>📅 Created</h3>
                        <p>${this.formatTimestamp(checkpoint.timestamp)}</p>
                    </div>
                    <div class="detail-section">
                        <h3>🎯 Goal</h3>
                        <p>${checkpoint.goal || 'No goal recorded'}</p>
                    </div>
                    <div class="detail-section">
                        <h3>📋 Summary</h3>
                        <p>${checkpoint.manifest || checkpoint.summary || 'No summary available'}</p>
                    </div>
                    <div class="detail-section">
                        <h3>💾 Stats</h3>
                        <p>${checkpoint.message_count || 0} messages archived</p>
                    </div>
                </div>
            `;

            // Re-bind close button
            content.querySelector('.close-modal').addEventListener('click', () => parentModal.remove());
            content.querySelector('.back-btn').addEventListener('click', () => {
                parentModal.remove();
                this.openCheckpointModal();
            });

        } catch (error) {
            console.error('📊 [ContextWheel] Failed to load checkpoint:', error);
        }
    }

    /**
     * Open Professional Prompt Editor Modal
     * Full CRUD: Select, Create, Edit, Delete - Read-only for defaults
     */
    async openPromptEditorModal() {
        // Remove existing modal if any
        document.querySelector('.prompt-editor-modal')?.remove();

        const modal = document.createElement('div');
        modal.className = 'prompt-editor-modal';
        modal.innerHTML = `
            <div class="pem-overlay" style="position: fixed; inset: 0; background: rgba(0,0,0,0.7); z-index: 10000; display: flex; align-items: center; justify-content: center; backdrop-filter: blur(4px);"></div>
            <div class="pem-container" style="position: fixed; top: 50%; left: 50%; transform: translate(-50%, -50%); width: 700px; max-height: 85vh; background: linear-gradient(180deg, #1a1a2e 0%, #16162a 100%); border-radius: 16px; border: 1px solid #333; box-shadow: 0 25px 50px rgba(0,0,0,0.5); z-index: 10001; display: flex; flex-direction: column; overflow: hidden;">
                
                <!-- Header -->
                <div style="padding: 20px 24px; border-bottom: 1px solid #333; display: flex; justify-content: space-between; align-items: center; background: linear-gradient(135deg, #1e1e3a, #1a1a2e);">
                    <div>
                        <h2 style="margin: 0; font-size: 18px; color: #fff; display: flex; align-items: center; gap: 8px;">
                            <span style="background: linear-gradient(135deg, #8b5cf6, #6366f1); padding: 6px 8px; border-radius: 8px;">📝</span>
                            SRE Prompt Editor
                        </h2>
                        <p style="margin: 4px 0 0 0; font-size: 11px; color: #888;">Customize how the AI summarizes conversations</p>
                    </div>
                    <button class="pem-close" style="background: #333; border: none; color: #888; width: 32px; height: 32px; border-radius: 8px; cursor: pointer; font-size: 16px; transition: all 0.2s;">&times;</button>
                </div>
                
                <!-- Content -->
                <div style="display: flex; flex: 1; overflow: hidden;">
                    
                    <!-- Left: Prompt List -->
                    <div style="width: 200px; border-right: 1px solid #333; display: flex; flex-direction: column;">
                        <div style="padding: 12px; border-bottom: 1px solid #333; display: flex; justify-content: space-between; align-items: center;">
                            <span style="font-size: 12px; font-weight: 600; color: #888; text-transform: uppercase;">Prompts</span>
                            <button id="pem-btn-new" style="background: #22c55e; border: none; color: white; padding: 4px 8px; border-radius: 4px; font-size: 10px; cursor: pointer; font-weight: 600;">+ New</button>
                        </div>
                        <div id="pem-prompt-list" style="flex: 1; overflow-y: auto; padding: 8px;">
                            <div style="text-align: center; color: #666; font-size: 11px; padding: 20px;">Loading...</div>
                        </div>
                    </div>
                    
                    <!-- Right: Editor -->
                    <div style="flex: 1; display: flex; flex-direction: column;">
                        <div style="padding: 12px 16px; border-bottom: 1px solid #333; display: flex; justify-content: space-between; align-items: center;">
                            <div>
                                <span id="pem-editor-title" style="font-size: 14px; font-weight: 600; color: #ddd;">Select a prompt</span>
                                <span id="pem-readonly-badge" style="display: none; background: #666; color: #ccc; font-size: 9px; padding: 2px 6px; border-radius: 4px; margin-left: 8px;">READ ONLY</span>
                            </div>
                            <div style="display: flex; gap: 8px;">
                                <button id="pem-btn-save" style="display: none; background: #3b82f6; border: none; color: white; padding: 6px 12px; border-radius: 6px; font-size: 11px; cursor: pointer; font-weight: 500;">💾 Save</button>
                                <button id="pem-btn-use" style="display: none; background: linear-gradient(135deg, #8b5cf6, #6366f1); border: none; color: white; padding: 6px 12px; border-radius: 6px; font-size: 11px; cursor: pointer; font-weight: 500;">✓ Use This</button>
                                <button id="pem-btn-delete" style="display: none; background: #ef4444; border: none; color: white; padding: 6px 12px; border-radius: 6px; font-size: 11px; cursor: pointer; font-weight: 500;">🗑️</button>
                            </div>
                        </div>
                        <textarea id="pem-editor" style="flex: 1; background: #0d0d1a; border: none; padding: 16px; font-family: 'Consolas', 'Monaco', monospace; font-size: 12px; line-height: 1.6; color: #ddd; resize: none; outline: none;" placeholder="Select a prompt from the list to view or edit..."></textarea>
                    </div>
                </div>
                
                <!-- Footer -->
                <div style="padding: 12px 20px; border-top: 1px solid #333; display: flex; justify-content: space-between; align-items: center; background: #16162a;">
                    <span id="pem-status" style="font-size: 11px; color: #888;">Active: <strong id="pem-active-name" style="color: #8b5cf6;">default-1</strong></span>
                    <button class="pem-close" style="background: #333; border: none; color: #ddd; padding: 8px 16px; border-radius: 6px; font-size: 12px; cursor: pointer;">Close</button>
                </div>
            </div>
        `;

        document.body.appendChild(modal);

        // State
        let prompts = [];
        let selectedPrompt = null;
        let activePrompt = 'default-1';

        // Elements
        const listEl = modal.querySelector('#pem-prompt-list');
        const editorEl = modal.querySelector('#pem-editor');
        const titleEl = modal.querySelector('#pem-editor-title');
        const readonlyBadge = modal.querySelector('#pem-readonly-badge');
        const activeNameEl = modal.querySelector('#pem-active-name');
        const btnSave = modal.querySelector('#pem-btn-save');
        const btnUse = modal.querySelector('#pem-btn-use');
        const btnDelete = modal.querySelector('#pem-btn-delete');
        const btnNew = modal.querySelector('#pem-btn-new');

        // Load prompts
        const loadPrompts = async () => {
            try {
                const res = await fetch('/api/sre-prompts/list', { method: 'POST' });
                const data = await res.json();
                prompts = data.prompts || [];
                activePrompt = data.selected || 'default-1';
                activeNameEl.textContent = activePrompt;
                renderList();
            } catch (e) {
                listEl.innerHTML = '<div style="color: #ef4444; padding: 12px; font-size: 11px;">Error loading prompts</div>';
            }
        };

        // Render list
        const renderList = () => {
            listEl.innerHTML = prompts.length === 0
                ? '<div style="color: #666; font-size: 11px; padding: 20px; text-align: center;">No prompts found</div>'
                : prompts.map(p => `
                    <div class="pem-item" data-name="${p.name}" style="padding: 10px 12px; margin-bottom: 4px; border-radius: 6px; cursor: pointer; display: flex; justify-content: space-between; align-items: center; background: ${selectedPrompt === p.name ? '#3b82f6' : '#1e1e3a'}; transition: all 0.15s;">
                        <span style="font-size: 12px; color: ${selectedPrompt === p.name ? '#fff' : '#ddd'}; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">${p.name}</span>
                        <div style="display: flex; gap: 4px;">
                            ${p.is_default ? '<span style="background: #666; color: #ccc; font-size: 8px; padding: 2px 4px; border-radius: 3px;">🔒</span>' : ''}
                            ${p.name === activePrompt ? '<span style="background: #22c55e; color: white; font-size: 8px; padding: 2px 4px; border-radius: 3px;">✓ Active</span>' : ''}
                        </div>
                    </div>
                `).join('');

            // Add click handlers
            listEl.querySelectorAll('.pem-item').forEach(item => {
                item.addEventListener('click', () => selectPrompt(item.dataset.name));
                item.addEventListener('mouseenter', () => { if (selectedPrompt !== item.dataset.name) item.style.background = '#252540'; });
                item.addEventListener('mouseleave', () => { if (selectedPrompt !== item.dataset.name) item.style.background = '#1e1e3a'; });
            });
        };

        // Select prompt
        const selectPrompt = async (name) => {
            selectedPrompt = name;
            renderList();

            const prompt = prompts.find(p => p.name === name);
            const isDefault = prompt?.is_default || name.startsWith('default-');

            titleEl.textContent = name;
            readonlyBadge.style.display = isDefault ? 'inline' : 'none';
            editorEl.readOnly = isDefault;
            editorEl.style.color = isDefault ? '#888' : '#ddd';

            btnSave.style.display = isDefault ? 'none' : 'inline-block';
            btnUse.style.display = 'inline-block';
            btnDelete.style.display = isDefault ? 'none' : 'inline-block';

            // Load content
            editorEl.value = 'Loading...';
            try {
                console.log('📊 [PromptEditor] Loading prompt:', name);
                const res = await fetch('/api/sre-prompts/get', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name })
                });
                const data = await res.json();
                console.log('📊 [PromptEditor] Response:', data);
                editorEl.value = data.content || '(No content found - prompt file may not exist)';
            } catch (e) {
                editorEl.value = '(Error loading prompt content)';
            }
        };

        // Save prompt
        btnSave.addEventListener('click', async () => {
            if (!selectedPrompt) return;
            try {
                await fetch('/api/sre-prompts/save', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name: selectedPrompt, content: editorEl.value })
                });
                btnSave.textContent = '✓ Saved!';
                setTimeout(() => btnSave.textContent = '💾 Save', 1500);
            } catch (e) {
                if (typeof showToast === 'function') showToast('Failed to save: ' + e.message, 'error');
            }
        });

        // Use prompt
        btnUse.addEventListener('click', async () => {
            if (!selectedPrompt) return;
            try {
                await fetch('/api/sre-prompts/select', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name: selectedPrompt })
                });
                activePrompt = selectedPrompt;
                activeNameEl.textContent = activePrompt;
                renderList();
                btnUse.textContent = '✓ Active!';
                setTimeout(() => btnUse.textContent = '✓ Use This', 1500);
            } catch (e) {
                if (typeof showToast === 'function') showToast('Failed to activate: ' + e.message, 'error');
            }
        });

        // Delete prompt
        btnDelete.addEventListener('click', async () => {
            if (!selectedPrompt) return;
            if (!confirm(`Delete prompt "${selectedPrompt}"?`)) return;
            try {
                await fetch('/api/sre-prompts/delete', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name: selectedPrompt })
                });
                await loadPrompts();
                selectedPrompt = null;
                editorEl.value = '';
                titleEl.textContent = 'Select a prompt';
                btnSave.style.display = 'none';
                btnUse.style.display = 'none';
                btnDelete.style.display = 'none';
            } catch (e) {
                if (typeof showToast === 'function') showToast('Failed to delete: ' + e.message, 'error');
            }
        });

        // New prompt
        btnNew.addEventListener('click', async () => {
            const name = prompt('Enter name for new prompt (letters, numbers, - and _ only):');
            if (!name) return;
            if (!/^[a-zA-Z0-9_-]+$/.test(name)) {
                if (typeof showToast === 'function') showToast('Invalid name. Use only letters, numbers, underscores, and dashes.', 'warning');
                return;
            }
            if (name.startsWith('default-')) {
                if (typeof showToast === 'function') showToast('Cannot create prompts starting with "default-"', 'warning');
                return;
            }

            const template = `<!-- SRE Prompt: ${name} -->
<!-- Created: ${new Date().toISOString()} -->

<SYSTEM_INSTRUCTION>
You are the Site Reliability Engineer (SRE) for this session.
Generate a high-fidelity state manifest that preserves:
- User's goal and progress
- Decisions made and rationale
- Key technical details
- Active work items
</SYSTEM_INSTRUCTION>

<OUTPUT_FORMAT>
Return a structured manifest that future AI instances can use
to resume work with full context.
</OUTPUT_FORMAT>
`;

            try {
                await fetch('/api/sre-prompts/save', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name, content: template })
                });
                await loadPrompts();
                selectPrompt(name);
            } catch (e) {
                if (typeof showToast === 'function') showToast('Failed to create: ' + e.message, 'error');
            }
        });

        // Close handlers
        modal.querySelectorAll('.pem-close, .pem-overlay').forEach(el => {
            el.addEventListener('click', () => modal.remove());
        });

        // Load initial data
        await loadPrompts();
    }


    /**
     * Open checkpoint edit modal
     */
    async editCheckpoint(checkpointNumber) {
        try {
            // Fetch checkpoint data
            const res = await fetch('/api/checkpoints/get', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    checkpoint: checkpointNumber,
                    chat: this.currentChat || 'default.json'
                })
            });
            const checkpoint = await res.json();

            const overlay = document.querySelector('.checkpoint-modal');
            if (!overlay) return;

            // Backup current content
            const originalContent = overlay.querySelector('.checkpoint-modal-content').innerHTML;

            overlay.querySelector('.checkpoint-modal-content').innerHTML = `
                <div class="checkpoint-modal-header">
                    <h2>✏️ Edit Checkpoint ${checkpointNumber}</h2>
                    <div class="header-actions">
                        <button class="back-to-list">← Back</button>
                        <button class="close-modal">✕</button>
                    </div>
                </div>
                <div style="padding: 20px;">
                    <label style="color: #888; font-size: 12px; display: block; margin-bottom: 8px;">Manifest Content (XML)</label>
                    <textarea id="edit-manifest-textarea" 
                        style="width: 100%; height: 350px; background: #0d0d1a; border: 1px solid #333; border-radius: 4px; padding: 10px; color: #ddd; font-family: monospace; font-size: 12px; resize: vertical;"
                    >${this.escapeHtml(checkpoint.manifest || '')}</textarea>
                    <div style="margin-top: 15px; display: flex; gap: 10px;">
                        <button id="save-manifest-btn"
                            style="padding: 10px 20px; background: #a855f7; border: none; border-radius: 6px; color: white; cursor: pointer; font-weight: bold;">
                            💾 Save Changes
                        </button>
                        <button class="back-to-list"
                            style="padding: 10px 20px; background: #333; border: 1px solid #444; border-radius: 6px; color: #888; cursor: pointer;">
                            Cancel
                        </button>
                    </div>
                </div>
            `;

            // Add event listeners
            const restoreList = () => {
                // Re-render list by re-opening modal logic effectively
                // Actually easier to just re-fetch and render or restore HTML if we didn't change data.
                // But after save we want refresh. So let's re-open.
                document.querySelector('.checkpoint-modal').remove();
                this.openCheckpointModal();
            };

            overlay.querySelectorAll('.back-to-list').forEach(btn => {
                btn.addEventListener('click', restoreList);
            });
            overlay.querySelector('.close-modal').addEventListener('click', () => overlay.remove());
            overlay.querySelector('#save-manifest-btn').addEventListener('click', () => this.saveCheckpointEdit(checkpointNumber));

        } catch (error) {
            console.error('Failed to load checkpoint for editing:', error);
            if (typeof showToast === 'function') showToast('Failed to load checkpoint: ' + error.message, 'error');
        }
    }

    /**
     * Save checkpoint edit
     */
    async saveCheckpointEdit(checkpointNumber) {
        const textarea = document.getElementById('edit-manifest-textarea');
        if (!textarea) return;

        try {
            const res = await fetch('/api/checkpoints/edit', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    chat: this.currentChat,
                    checkpoint_number: checkpointNumber,
                    manifest: textarea.value
                })
            });

            if (!res.ok) throw new Error('Failed to save');

            if (typeof showToast === 'function') showToast('Checkpoint saved successfully!', 'success');
            document.querySelector('.checkpoint-modal').remove();
            this.openCheckpointModal(); // Return to list
        } catch (error) {
            if (typeof showToast === 'function') showToast('Failed to save: ' + error.message, 'error');
        }
    }

    /**
     * Re-summarize a checkpoint using SRE agent
     */
    async resummmarizeCheckpoint(checkpointNumber) {
        if (!confirm(`Re-summarize Checkpoint ${checkpointNumber}?\n\nThis will regenerate the manifest using the SRE agent.`)) {
            return;
        }

        try {
            const btn = document.querySelector(`.resummarize-checkpoint-btn[data-num="${checkpointNumber}"]`);
            if (btn) {
                btn.textContent = '⏳ Working...';
                btn.disabled = true;
            }

            const res = await fetch('/api/checkpoints/regenerate', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    chat: this.currentChat,
                    checkpoint_number: checkpointNumber
                })
            });

            if (!res.ok) {
                const err = await res.json();
                throw new Error(err.error || 'Failed to regenerate');
            }

            if (typeof showToast === 'function') showToast('Checkpoint re-summarized successfully!', 'success');
            document.querySelector('.checkpoint-modal').remove();
            this.openCheckpointModal(); // Refresh modal
        } catch (error) {
            if (typeof showToast === 'function') showToast('Failed to re-summarize: ' + error.message, 'error');
            // Reset button
            const btn = document.querySelector(`.resummarize-checkpoint-btn[data-num="${checkpointNumber}"]`);
            if (btn) {
                btn.textContent = '🔄 Re-summarize';
                btn.disabled = false;
            }
        }
    }

    /**
     * Format timestamp for display.
     */
    formatTimestamp(timestamp) {
        if (!timestamp) return 'Unknown';
        try {
            const date = new Date(timestamp);
            return date.toLocaleString();
        } catch {
            return timestamp;
        }
    }
    /**
     * Escape HTML special characters
     */
    escapeHtml(text) {
        const div = document.createElement('div');
        div.textContent = text;
        return div.innerHTML;
    }
}

// Export for use in other files
if (typeof module !== 'undefined' && module.exports) {
    module.exports = ContextWheel;
}
