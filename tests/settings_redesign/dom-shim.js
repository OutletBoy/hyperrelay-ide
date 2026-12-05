/*
 * Minimal document shim for settings-redesign node tests.
 * createElement-based production code only; no HTML parser.
 */
'use strict';

function matches(el, sel) {
    if (!sel) return false;
    if (sel.charAt(0) === '#') {
        return el.getAttribute('id') === sel.slice(1);
    }
    if (sel.charAt(0) === '.') {
        return (' ' + (el.className || '') + ' ').indexOf(' ' + sel.slice(1) + ' ') !== -1;
    }
    if (sel.charAt(0) === '[') {
        const inner = sel.slice(1, -1);
        const eq = inner.indexOf('=');
        if (eq === -1) return el.getAttribute(inner) != null;
        const k = inner.slice(0, eq);
        let v = inner.slice(eq + 1);
        if ((v.charAt(0) === '"' && v.charAt(v.length - 1) === '"')
            || (v.charAt(0) === "'" && v.charAt(v.length - 1) === "'")) {
            v = v.slice(1, -1);
        }
        return el.getAttribute(k) === v;
    }
    if (sel.indexOf('[') !== -1) {
        const tag = sel.slice(0, sel.indexOf('[')).toUpperCase();
        const rest = sel.slice(sel.indexOf('['));
        return el.tagName === tag && matches(el, rest);
    }
    return el.tagName === String(sel).toUpperCase();
}

function walk(node, fn) {
    (node.children || []).forEach((c) => {
        fn(c);
        walk(c, fn);
    });
}

function makeEl(tag) {
    const attrs = Object.create(null);
    const listeners = Object.create(null);
    const children = [];
    const el = {
        nodeType: 1,
        tagName: String(tag).toUpperCase(),
        children: children,
        childNodes: children,
        get firstChild() { return children.length ? children[0] : null; },
        parentNode: null,
        className: '',
        style: {},
        dataset: {},
        disabled: false,
        hidden: false,
        value: '',
        checked: false,
        innerHTML: '',
        _text: '',
        _listeners: listeners,
        setAttribute(k, v) {
            attrs[k] = String(v);
            if (k === 'id' && global.document && global.document._byId) {
                global.document._byId[String(v)] = el;
            }
            if (k.indexOf('data-') === 0) {
                const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
                el.dataset[camel] = String(v);
            }
        },
        getAttribute(k) {
            if (k === 'class') return el.className || null;
            return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null;
        },
        hasAttribute(k) {
            return Object.prototype.hasOwnProperty.call(attrs, k);
        },
        removeAttribute(k) {
            delete attrs[k];
        },
        appendChild(child) {
            if (!child) return child;
            child.parentNode = el;
            children.push(child);
            return child;
        },
        insertBefore(child, ref) {
            const at = ref ? children.indexOf(ref) : -1;
            if (at === -1) return el.appendChild(child);
            child.parentNode = el;
            children.splice(at, 0, child);
            return child;
        },
        removeChild(child) {
            const i = children.indexOf(child);
            if (i !== -1) children.splice(i, 1);
            if (child) child.parentNode = null;
            return child;
        },
        querySelector(sel) {
            const all = el.querySelectorAll(sel);
            return all.length ? all[0] : null;
        },
        querySelectorAll(sel) {
            const out = [];
            walk(el, (c) => { if (matches(c, sel)) out.push(c); });
            return out;
        },
        addEventListener(type, fn) {
            (listeners[type] || (listeners[type] = [])).push(fn);
        },
        removeEventListener(type, fn) {
            const list = listeners[type];
            if (!list) return;
            const i = list.indexOf(fn);
            if (i !== -1) list.splice(i, 1);
        },
        dispatchEvent(evt) {
            const list = listeners[evt.type] || [];
            list.slice().forEach((fn) => fn(evt));
            return true;
        },
        focus() {
            if (global.document) global.document.activeElement = el;
        },
        click() {
            el.dispatchEvent({ type: 'click', target: el, preventDefault() {}, stopPropagation() {} });
        },
        contains(node) {
            if (node === el) return true;
            let cur = node;
            while (cur && cur.parentNode) {
                if (cur.parentNode === el) return true;
                cur = cur.parentNode;
            }
            return false;
        },
        closest(sel) {
            let cur = el;
            while (cur && cur.nodeType === 1) {
                if (matches(cur, sel)) return cur;
                cur = cur.parentNode;
            }
            return null;
        },
        scrollIntoView() {},
        getBoundingClientRect() {
            return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 };
        }
    };
    Object.defineProperty(el, 'textContent', {
        get() {
            if (children.length) {
                return children.map((c) => c.textContent || c.data || '').join('');
            }
            return el._text || '';
        },
        set(v) {
            el._text = v == null ? '' : String(v);
        },
        configurable: true
    });
    Object.defineProperty(el, 'classList', {
        value: {
            contains(cls) {
                return (' ' + el.className + ' ').indexOf(' ' + cls + ' ') !== -1;
            },
            add(cls) {
                if (!this.contains(cls)) el.className = (el.className + ' ' + cls).trim();
            },
            remove(cls) {
                el.className = el.className.split(/\s+/).filter((c) => c && c !== cls).join(' ');
            },
            toggle(cls) {
                if (this.contains(cls)) this.remove(cls);
                else this.add(cls);
            }
        }
    });
    return el;
}

function installDom() {
    const byId = Object.create(null);
    const body = makeEl('body');
    const docListeners = Object.create(null);
    const document = {
        _byId: byId,
        body: body,
        documentElement: makeEl('html'),
        activeElement: null,
        createElement: makeEl,
        createTextNode(text) {
            return { nodeType: 3, data: String(text), textContent: String(text), parentNode: null };
        },
        getElementById(id) {
            return byId[id] || null;
        },
        querySelector(sel) {
            if (sel.charAt(0) === '#') return byId[sel.slice(1)] || null;
            return body.querySelector(sel);
        },
        querySelectorAll(sel) {
            return body.querySelectorAll(sel);
        },
        addEventListener(type, fn) {
            (docListeners[type] || (docListeners[type] = [])).push(fn);
        },
        removeEventListener(type, fn) {
            const list = docListeners[type];
            if (!list) return;
            const i = list.indexOf(fn);
            if (i !== -1) list.splice(i, 1);
        },
        dispatchEvent(evt) {
            const list = docListeners[evt.type] || [];
            list.slice().forEach((fn) => fn(evt));
            return true;
        }
    };
    document.documentElement.appendChild(body);
    const windowObj = global.window || {};
    windowObj.document = document;
    windowObj.localStorage = windowObj.localStorage || {
        _store: Object.create(null),
        getItem(k) { return Object.prototype.hasOwnProperty.call(this._store, k) ? this._store[k] : null; },
        setItem(k, v) { this._store[k] = String(v); },
        removeItem(k) { delete this._store[k]; }
    };
    global.window = windowObj;
    global.document = document;
    return { document: document, window: windowObj, makeEl: makeEl };
}

module.exports = { installDom, makeEl, matches };
