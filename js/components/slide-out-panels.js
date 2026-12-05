/**
 * slide-out-panels.js -- the shells of the two right-side slide-out panels.
 *
 *   #orchestra-panel  "Over Time"  -- filled by orchestra/orchestra-panel.js
 *                                     (#orchestra-panel-content,
 *                                     #orchestra-status-badge) and
 *                                     orchestra/overtime-panel.js
 *                                     (#overtime-approve-toggle)
 *   #autopilot-panel  "Autopilot"  -- filled by autopilot-panel.js
 *                                     (#autopilot-task-list, #autopilot-detail,
 *                                     #autopilot-queue-count)
 *
 * Both used to be static markup in index.html. They are built here, once, the
 * moment js/app.js imports this module -- which it does BEFORE either owner --
 * so every id the owners look up exists by the time any of them runs. The
 * shells keep their place in the page: just before #bypass-consent-root, as
 * they were. Built with the DOM API (no structural innerHTML); every button
 * reaches its owner through the same window global the old inline onclick
 * named, looked up at click time.
 *
 * Guide: docs/Master-Project-Guide/rebuild/frontend/index-html.md
 */

function el(tag, props, children) {
    const node = document.createElement(tag);
    const p = props || {};
    if (p.id) node.id = p.id;
    if (p.cls) node.className = p.cls;
    if (p.title) node.title = p.title;
    if (p.text) node.textContent = p.text;
    if (p.onClick) node.addEventListener('click', p.onClick);
    (children || []).forEach((child) => node.appendChild(child));
    return node;
}

function icon(cls) {
    return el('i', { cls });
}

function callGlobal(name) {
    return () => {
        const fn = window[name];
        if (typeof fn === 'function') fn();
    };
}

function headerButton(title, hover, iconCls, onClick) {
    return el('button', {
        cls: 'p-1 text-gray-400 ' + hover + ' transition-colors', title, onClick,
    }, [icon(iconCls + ' text-xs')]);
}

function header(iconCls, label, badge, buttons) {
    return el('div', { cls: 'h-10 flex items-center justify-between px-3 border-b border-[#27272a] bg-[#18181b]' }, [
        el('div', { cls: 'flex items-center space-x-2' }, [
            icon(iconCls + ' text-sm'),
            el('span', { cls: 'text-sm font-semibold text-gray-200', text: label }),
            badge,
        ]),
        el('div', { cls: 'flex items-center space-x-1' }, buttons),
    ]);
}

const SHELL_CLASSES = 'fixed top-0 right-0 h-full bg-[#1a1a1d] border-l shadow-2xl z-40 transform '
    + 'translate-x-full transition-transform duration-300 ease-in-out flex flex-col';

function buildOrchestraPanel() {
    const toggleSupervisor = () => {
        if (window._supervisorChatWindow) window._supervisorChatWindow.toggle();
    };
    return el('div', { id: 'orchestra-panel', cls: 'w-[340px] border-emerald-500/30 ' + SHELL_CLASSES }, [
        header('fa-solid fa-sitemap text-emerald-400', 'Over Time',
            el('span', {
                id: 'orchestra-status-badge',
                cls: 'text-[9px] bg-gray-600/40 text-gray-400 px-1.5 py-0.5 rounded-full font-bold',
                text: 'Idle',
            }), [
                headerButton('Open Supervisor Chat Window', 'hover:text-purple-400', 'fa-solid fa-brain', toggleSupervisor),
                headerButton('Refresh status', 'hover:text-emerald-400', 'fa-solid fa-sync-alt', callGlobal('refreshOrchestraPanel')),
                headerButton('Close', 'hover:text-white', 'fa-solid fa-times', callGlobal('closeOrchestraPanel')),
            ]),
        el('div', { id: 'orchestra-panel-content', cls: 'flex-1 overflow-y-auto' }, [
            el('div', { cls: 'p-4 text-center text-gray-500 text-xs' }, [
                icon('fa-solid fa-sitemap text-2xl text-emerald-500/30 mb-2'),
                el('p', { cls: 'mt-2', text: 'No Over Time session.' }),
                el('p', { cls: 'mt-1 text-gray-600', text: 'Select ⏱ Over Time mode to begin.' }),
            ]),
        ]),
        el('div', { cls: 'px-3 py-2 border-t border-[#27272a] bg-[#18181b]' }, [
            el('div', { id: 'overtime-approve-toggle' }),
        ]),
    ]);
}

function buildAutopilotPanel() {
    return el('div', { id: 'autopilot-panel', cls: 'w-[320px] border-cyan-500/30 ' + SHELL_CLASSES }, [
        header('fa-solid fa-robot text-cyan-400', 'Autopilot',
            el('span', {
                id: 'autopilot-queue-count',
                cls: 'text-[10px] bg-cyan-600/80 text-white px-1.5 py-0.5 rounded-full font-bold',
                text: '0',
            }), [
                headerButton('Import tasks from implementation plan', 'hover:text-cyan-400', 'fa-solid fa-file-import', callGlobal('_autopilotImportPlan')),
                headerButton('Refresh queue', 'hover:text-cyan-400', 'fa-solid fa-sync-alt', callGlobal('refreshAutopilotPanel')),
                headerButton('Close', 'hover:text-white', 'fa-solid fa-times', callGlobal('closeAutopilotPanel')),
            ]),
        el('div', { id: 'autopilot-task-list', cls: 'flex-1 overflow-y-auto p-2 space-y-1' }, [
            el('div', { cls: 'text-center text-gray-500 py-8' }, [
                icon('fa-solid fa-robot text-3xl mb-2 text-cyan-400/30'),
                el('p', { cls: 'text-xs', text: 'No autopilot tasks' }),
            ]),
        ]),
        el('div', { id: 'autopilot-detail', cls: 'overflow-y-auto max-h-[40vh]' }),
        el('div', { cls: 'px-3 py-2 border-t border-[#27272a] bg-[#18181b] text-[10px] text-gray-500' }, [
            icon('fa-solid fa-shield-halved mr-1 text-cyan-400/50'),
            el('span', { text: 'Invariant D: Human merge gate required' }),
        ]),
    ]);
}

/** Build both shells once. Safe to call again: an existing panel is kept. */
export function mountSlideOutPanels(doc = document) {
    const body = doc.body;
    if (!body) return;
    const anchor = doc.getElementById('bypass-consent-root');
    const place = (node) => {
        if (anchor && anchor.parentNode === body) body.insertBefore(node, anchor);
        else body.appendChild(node);
    };
    if (!doc.getElementById('orchestra-panel')) place(buildOrchestraPanel());
    if (!doc.getElementById('autopilot-panel')) place(buildAutopilotPanel());
}

mountSlideOutPanels();
