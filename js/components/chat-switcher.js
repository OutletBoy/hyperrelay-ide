function createNode(tagName, className, text) {
    const node = document.createElement(tagName);
    if (className) {
        node.className = className;
    }
    if (text !== undefined) {
        node.textContent = text;
    }
    return node;
}

function normalizeChatLabel(chatFile) {
    return String(chatFile || 'default.json').replace(/\.json$/i, '') || 'default';
}

function getAvailableChats() {
    return Array.isArray(window.availableChats) ? window.availableChats : [];
}

function getCurrentChat() {
    return String(window.currentChat || 'default.json').trim() || 'default.json';
}

function getHeartbeatStateForChat(chatFile) {
    if (window.HeartbeatModeController && typeof window.HeartbeatModeController.getHeartbeatStateForChat === 'function') {
        return window.HeartbeatModeController.getHeartbeatStateForChat(chatFile) || { state: 'stopped' };
    }
    const indicators = window.heartbeatChatIndicators;
    if (indicators && typeof indicators === 'object' && indicators[chatFile]) {
        return indicators[chatFile];
    }
    return { state: 'stopped' };
}

function getHeartbeatStateClasses(state, selected) {
    if (state === 'active') {
        return selected
            ? 'border-rose-400/60 bg-rose-500/15 text-rose-100'
            : 'border-rose-500/25 bg-rose-500/5 text-rose-200';
    }
    if (state === 'sleeping') {
        return selected
            ? 'border-sky-400/50 bg-sky-500/10 text-sky-100'
            : 'border-sky-500/20 bg-sky-500/5 text-sky-200';
    }
    if (state === 'alerting') {
        return selected
            ? 'border-amber-400/60 bg-amber-500/15 text-amber-100'
            : 'border-amber-500/25 bg-amber-500/5 text-amber-200';
    }
    return selected
        ? 'border-slate-600 bg-slate-800/80 text-gray-100'
        : 'border-slate-700 bg-[#27272a] text-gray-300';
}

function buildHeartbeatDot(state, selected) {
    const dot = createNode('span', 'inline-flex h-2.5 w-2.5 shrink-0 rounded-full border');
    dot.dataset.heartbeatState = state;
    if (state === 'active') {
        dot.classList.add('border-rose-300', 'bg-rose-400', selected ? 'animate-pulse' : 'opacity-90');
    } else if (state === 'sleeping') {
        dot.classList.add('border-sky-300', 'bg-sky-400/80');
    } else if (state === 'alerting') {
        dot.classList.add('border-amber-300', 'bg-amber-400', 'animate-pulse');
    } else {
        dot.classList.add('border-slate-600', 'bg-slate-700');
    }
    return dot;
}

class ChatSwitcher {
    constructor(hostId = 'chat-switcher-host', legacySelectId = 'chat-selector') {
        this.hostId = hostId;
        this.legacySelectId = legacySelectId;
        this.host = null;
        this.legacySelect = null;
        this.root = null;
        this.button = null;
        this.labelNode = null;
        this.stateNode = null;
        this.panel = null;
        this.list = null;
        this.isOpen = false;
        this._boundDocumentClick = this._handleDocumentClick.bind(this);
    }

    mount() {
        this.host = document.getElementById(this.hostId);
        this.legacySelect = document.getElementById(this.legacySelectId);
        if (!this.host) {
            return;
        }
        if (!this.root) {
            this.root = createNode('div', 'relative min-w-[160px] max-w-[240px]');
            this.button = createNode('button', 'flex w-full items-center justify-between gap-2 rounded border border-slate-700 bg-[#27272a] px-2 py-1 text-left text-xs text-gray-200 transition-colors hover:border-rose-400/30 focus:outline-none');
            this.button.type = 'button';
            this.button.setAttribute('aria-expanded', 'false');
            this.button.addEventListener('click', () => this.toggle());

            const content = createNode('div', 'flex min-w-0 items-center gap-2 overflow-hidden');
            this.stateNode = buildHeartbeatDot('stopped', false);
            this.labelNode = createNode('span', 'truncate');
            content.appendChild(this.stateNode);
            content.appendChild(this.labelNode);
            this.button.appendChild(content);
            this.button.appendChild(createNode('span', 'text-[10px] text-gray-500', '▾'));

            this.panel = createNode('div', 'absolute left-0 top-[calc(100%+6px)] z-30 hidden w-[260px] max-w-[70vw] rounded-xl border border-slate-800 bg-[#18181b] p-2 shadow-2xl');
            this.panel.dataset.heartbeatState = 'stopped';
            this.list = createNode('div', 'max-h-72 space-y-1 overflow-y-auto');
            this.panel.appendChild(this.list);

            this.root.appendChild(this.button);
            this.root.appendChild(this.panel);
            this.host.appendChild(this.root);
            document.addEventListener('click', this._boundDocumentClick, true);
        }
        this.sync();
    }

    _handleDocumentClick(event) {
        if (!this.root || !this.isOpen) {
            return;
        }
        if (this.root.contains(event.target)) {
            return;
        }
        this.close();
    }

    open() {
        if (!this.panel || !this.button) {
            return;
        }
        this.isOpen = true;
        this.panel.classList.remove('hidden');
        this.button.setAttribute('aria-expanded', 'true');
    }

    close() {
        if (!this.panel || !this.button) {
            return;
        }
        this.isOpen = false;
        this.panel.classList.add('hidden');
        this.button.setAttribute('aria-expanded', 'false');
    }

    toggle() {
        if (this.isOpen) {
            this.close();
            return;
        }
        this.open();
    }

    _renderList(chats, currentChat) {
        if (!this.list) {
            return;
        }
        this.list.replaceChildren();
        if (!chats.length) {
            const emptyState = createNode('div', 'rounded-lg border border-dashed border-slate-800 px-3 py-4 text-center text-xs text-gray-500', 'No chats yet');
            this.list.appendChild(emptyState);
            return;
        }

        chats.forEach((chatFile) => {
            const selected = chatFile === currentChat;
            const indicator = getHeartbeatStateForChat(chatFile);
            const state = String(indicator.state || 'stopped').trim() || 'stopped';
            const row = createNode('button', `flex w-full items-center justify-between gap-3 rounded-lg border px-3 py-2 text-left text-xs transition-colors hover:border-rose-400/30 ${getHeartbeatStateClasses(state, selected)}`);
            row.type = 'button';
            row.dataset.heartbeatState = state;
            row.setAttribute('aria-current', selected ? 'true' : 'false');
            row.addEventListener('click', async () => {
                this.close();
                if (typeof window.switchChat === 'function') {
                    await window.switchChat(chatFile);
                }
            });

            const left = createNode('div', 'flex min-w-0 items-center gap-2 overflow-hidden');
            left.appendChild(buildHeartbeatDot(state, selected));
            left.appendChild(createNode('span', 'truncate', normalizeChatLabel(chatFile)));
            row.appendChild(left);

            const right = createNode('div', 'flex items-center gap-2');
            if (state === 'sleeping') {
                right.appendChild(createNode('span', 'rounded-full border border-sky-500/30 px-1.5 py-0.5 text-[10px] text-sky-200', '💤'));
            } else if (state === 'alerting') {
                right.appendChild(createNode('span', 'rounded-full border border-amber-500/30 px-1.5 py-0.5 text-[10px] text-amber-200', '!'));
            }
            if (selected) {
                right.appendChild(createNode('span', 'text-[10px] text-gray-400', 'Current'));
            }
            row.appendChild(right);
            this.list.appendChild(row);
        });
    }

    sync() {
        this.host = document.getElementById(this.hostId);
        if (!this.host) {
            return;
        }
        if (!this.root) {
            this.mount();
            return;
        }

        const chats = getAvailableChats();
        const currentChat = getCurrentChat();
        const currentIndicator = getHeartbeatStateForChat(currentChat);
        const currentState = String(currentIndicator.state || 'stopped').trim() || 'stopped';

        this.button.dataset.heartbeatState = currentState;
        this.panel.dataset.heartbeatState = currentState;
        this.labelNode.textContent = normalizeChatLabel(currentChat);
        this.stateNode.replaceWith(buildHeartbeatDot(currentState, true));
        this.stateNode = this.button.querySelector('[data-heartbeat-state]');
        this._renderList(chats, currentChat);
    }
}

const chatSwitcher = new ChatSwitcher();
window.ChatSwitcher = chatSwitcher;

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => chatSwitcher.mount(), { once: true });
} else {
    chatSwitcher.mount();
}

document.addEventListener('hyperrelay:heartbeat-indicators-updated', () => {
    if (window.ChatSwitcher && typeof window.ChatSwitcher.sync === 'function') {
        window.ChatSwitcher.sync();
    }
});

document.addEventListener('hyperrelay:interaction-mode-committed', () => {
    if (window.ChatSwitcher && typeof window.ChatSwitcher.sync === 'function') {
        window.ChatSwitcher.sync();
    }
});

export { ChatSwitcher, chatSwitcher };
