let _infoTipDelegationBound = false;

function clearElement(element) {
    if (!element) return;
    while (element.firstChild) {
        element.removeChild(element.firstChild);
    }
}

function appendChildren(element, children = []) {
    const childList = Array.isArray(children) ? children : [children];
    childList.forEach((child) => {
        if (child === null || child === undefined || child === false) return;
        if (typeof child === 'string') {
            element.appendChild(document.createTextNode(child));
            return;
        }
        element.appendChild(child);
    });
    return element;
}

function setChildren(element, children = []) {
    clearElement(element);
    return appendChildren(element, children);
}

function createElement(tagName, options = {}, children = []) {
    const element = document.createElement(tagName);
    if (options.className) element.className = options.className;
    if (options.id) element.id = options.id;
    if (options.type) element.type = options.type;
    if (options.value !== undefined) element.value = options.value;
    if (options.checked !== undefined) element.checked = !!options.checked;
    if (options.placeholder !== undefined) element.placeholder = options.placeholder;
    if (options.title !== undefined) element.title = options.title;
    if (options.html !== undefined) element.innerHTML = options.html;
    if (options.text !== undefined) element.textContent = options.text;
    if (options.attrs) {
        Object.entries(options.attrs).forEach(([key, value]) => {
            if (value !== undefined && value !== null) {
                element.setAttribute(key, String(value));
            }
        });
    }
    if (options.dataset) {
        Object.entries(options.dataset).forEach(([key, value]) => {
            if (value !== undefined && value !== null) {
                element.dataset[key] = String(value);
            }
        });
    }
    if (options.on) {
        Object.entries(options.on).forEach(([eventName, handler]) => {
            if (typeof handler === 'function') {
                element.addEventListener(eventName, handler);
            }
        });
    }
    return appendChildren(element, children);
}

function escapeCustomizationHtml(value) {
    return String(value || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

// While Settings is open its notices use the Settings toast (settingslift S3):
// the old corner toast sat on top of the phone Settings title.
function _settingsIsOpen() {
    const body = document.body;
    if (body && body.getAttribute('data-sheet') === 'settings') return true;
    const modal = document.getElementById('settings-modal');
    return !!(modal && !modal.classList.contains('hidden'));
}

function showNotification(message, type = 'success') {
    if (_settingsIsOpen() && window.SettingsUndo && typeof window.SettingsUndo.showToast === 'function') {
        window.SettingsUndo.showToast(String(message || '').trim() || 'Done', {
            noUndo: true,
            tone: (type === 'error' || type === 'warning') ? 'warn' : undefined,
        });
        return;
    }
    const existing = document.getElementById('p16-toast');
    if (existing) existing.remove();

    const colors = {
        success: 'bg-green-600/90 text-green-100',
        error: 'bg-red-600/90 text-red-100',
        warning: 'bg-amber-600/90 text-amber-100',
        info: 'bg-sky-600/90 text-sky-100',
    };

    const toast = document.createElement('div');
    toast.id = 'p16-toast';
    toast.className = `fixed top-4 right-4 z-[9999] px-4 py-2 rounded-lg text-sm font-medium shadow-lg transition-opacity duration-300 ${colors[type] || colors.success}`;
    toast.textContent = String(message || '').trim() || 'Done';
    document.body.appendChild(toast);
    setTimeout(() => {
        toast.style.opacity = '0';
        setTimeout(() => toast.remove(), 300);
    }, 2500);
}

function _infoTip(text) {
    const safe = escapeCustomizationHtml(text);
    return '<span class="info-tip-wrap"><i class="fa-solid fa-circle-info info-tip-icon"></i><span class="info-tip-content">' + safe + '</span></span>';
}

function createInfoTipNode(text) {
    return createElement('span', { className: 'info-tip-wrap' }, [
        createElement('i', { className: 'fa-solid fa-circle-info info-tip-icon' }),
        createElement('span', { className: 'info-tip-content', text: String(text || '') }),
    ]);
}

function applySelectOptions(select, options = [], selectedValue = '') {
    if (!select) {
        return;
    }
    const normalizedSelectedValue = String(selectedValue || '').trim();
    clearElement(select);
    options.forEach((optionData) => {
        const value = String(optionData?.value || '').trim();
        if (!value) {
            return;
        }
        const option = createElement('option', {
            value,
            text: String(optionData?.label || value),
        });
        if (value === normalizedSelectedValue) {
            option.selected = true;
        }
        select.appendChild(option);
    });
}

function ensureInfoTipDelegation() {
    if (_infoTipDelegationBound) {
        return;
    }
    document.addEventListener('mouseenter', (event) => {
        const wrap = event.target.closest('.info-tip-wrap');
        if (!wrap) return;
        const tip = wrap.querySelector('.info-tip-content');
        if (!tip) return;
        const rect = wrap.getBoundingClientRect();
        const tipWidth = 280;
        tip.style.top = `${rect.bottom + 6}px`;
        tip.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - tipWidth - 8))}px`;
        tip.style.display = 'block';
    }, true);
    document.addEventListener('mouseleave', (event) => {
        const wrap = event.target.closest('.info-tip-wrap');
        if (!wrap) return;
        const tip = wrap.querySelector('.info-tip-content');
        if (tip) tip.style.display = 'none';
    }, true);
    _infoTipDelegationBound = true;
}

async function parseJsonResponse(response) {
    const rawText = await response.text();
    if (!rawText) {
        return {};
    }
    try {
        return JSON.parse(rawText);
    } catch (error) {
        return { ok: false, error: rawText, message: rawText };
    }
}

async function saveCustomizationsSection(section, value) {
    try {
        const res = await fetch('/api/customizations', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                section,
                value,
                expected_version: window.customizationsVersion,
            }),
        });
        const data = await parseJsonResponse(res);
        if (res.status === 409) {
            showNotification('Data was modified elsewhere. Reloading...', 'warning');
            await window.loadCustomizations?.();
            await window.renderActiveSettingsTab?.();
            return false;
        }
        if (!res.ok || data.ok === false) {
            showNotification('Save failed: ' + (data.message || data.error || 'Unknown error'), 'error');
            return false;
        }
        window.customizationsVersion = data.new_version;
        if (window.customizations) {
            window.customizations.version = data.new_version;
            window.customizations.updated_at = data.updated_at;
            if (window.customizations[section] && typeof value === 'object' && value !== null) {
                Object.assign(window.customizations[section], value);
            } else {
                window.customizations[section] = value;
            }
        }
        showNotification('Saved', 'success');
        return true;
    } catch (error) {
        showNotification('Save error: ' + error.message, 'error');
        return false;
    }
}

async function saveAiConfig(successMessage = 'Settings saved') {
    if (!window.aiConfig) {
        throw new Error('Config not loaded');
    }
    const response = await fetch('/api/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(window.aiConfig),
    });
    const payload = await parseJsonResponse(response);
    if (!response.ok) {
        throw new Error(payload.error || payload.message || `Failed with status ${response.status}`);
    }
    showNotification(successMessage, 'success');
    return payload;
}

async function ensureCustomizationsLoaded() {
    if (window.customizations) {
        return true;
    }
    await window.loadCustomizations?.();
    return !!window.customizations;
}

function getActiveAgentContext() {
    return {
        agentId: String(window.activeAgentId || '').trim(),
        chatFile: String(window.currentChat || 'default.json').trim() || 'default.json',
    };
}

window.showNotification = showNotification;
window._infoTip = _infoTip;
window.saveCustomizationsSection = saveCustomizationsSection;

export {
    _infoTip,
    appendChildren,
    applySelectOptions,
    clearElement,
    createElement,
    createInfoTipNode,
    ensureCustomizationsLoaded,
    ensureInfoTipDelegation,
    escapeCustomizationHtml,
    getActiveAgentContext,
    parseJsonResponse,
    saveAiConfig,
    saveCustomizationsSection,
    setChildren,
    showNotification,
};
