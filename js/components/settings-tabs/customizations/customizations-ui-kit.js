import {
    createElement,
    createInfoTipNode,
} from './customizations-shared.js';

function createFieldLabel(text, tipText = '') {
    const label = createElement('label', {
        className: 'text-[11px] uppercase tracking-wide text-gray-400 flex items-center gap-2',
    }, [createElement('span', { text })]);
    if (tipText) {
        label.appendChild(createInfoTipNode(tipText));
    }
    return label;
}

function createInputField({ id, label, placeholder = '', value = '', tipText = '', type = 'text', className = '' }) {
    return createElement('div', { className: 'space-y-1' }, [
        createFieldLabel(label, tipText),
        createElement('input', {
            id,
            type,
            value,
            placeholder,
            className: className || 'w-full rounded-lg border border-fuchsia-500/20 bg-[#1b1c20] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-fuchsia-500',
        }),
    ]);
}

function createTextareaField({ id, label, value = '', rows = 8, tipText = '', className = '' }) {
    return createElement('div', { className: 'space-y-1' }, [
        createFieldLabel(label, tipText),
        createElement('textarea', {
            id,
            className: className || 'w-full rounded-lg border border-fuchsia-500/20 bg-[#111216] px-3 py-3 text-sm text-gray-200 focus:outline-none focus:border-fuchsia-500 resize-y font-mono',
            attrs: { rows: String(rows) },
            text: value,
        }),
    ]);
}

function createActionButton(label, iconClass, onClick, variant = 'secondary', disabled = false) {
    const variants = {
        secondary: 'border border-slate-700 bg-slate-900/70 text-gray-300 hover:border-fuchsia-500/30 hover:text-white',
        primary: 'bg-fuchsia-600 text-white hover:bg-fuchsia-500',
        success: 'bg-emerald-600 text-white hover:bg-emerald-500',
        info: 'border border-cyan-500/30 bg-cyan-600/10 text-cyan-200 hover:bg-cyan-600/20',
        warning: 'border border-amber-500/30 bg-amber-600/10 text-amber-200 hover:bg-amber-600/20',
        danger: 'bg-red-600 text-white hover:bg-red-500',
    };
    return createElement('button', {
        className: `rounded-lg px-3 py-2 text-xs font-semibold transition-colors ${variants[variant] || variants.secondary} ${disabled ? 'opacity-50 cursor-not-allowed' : ''}`,
        attrs: { type: 'button', ...(disabled ? { disabled: 'disabled' } : {}) },
        on: disabled ? {} : { click: onClick },
    }, [createElement('i', { className: `fa-solid ${iconClass} mr-2` }), label]);
}

function createChip(text, className) {
    return createElement('span', { className, text });
}

export {
    createActionButton,
    createChip,
    createFieldLabel,
    createInputField,
    createTextareaField,
};
