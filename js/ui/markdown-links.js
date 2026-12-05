/**
 * One link renderer for every markdown-to-HTML path (chat-render.js and
 * format-pipeline.js). Reads marked v5+ link tokens (token.href, token.title,
 * this.parser.parseInline(token.tokens) with fallback to token.text) as well
 * as the pre-v5 three-argument (href, title, text) call shape.
 *
 * Plan: docs/PLANS/ide-product/2026-11-14-linkfix-links-show-and-open-in-a-new-tab.md
 */

import { escapeHtml } from '../core/utils.js';

const UNSAFE_SCHEME_RE = /^(?:javascript|data|vbscript):/i;
const NEW_TAB_SCHEME_RE = /^(?:https?:\/\/|mailto:)/i;
const ANY_SCHEME_RE = /^[a-z][a-z0-9+.-]*:/i;

function decodeSchemeObfuscation(value) {
    let cur = String(value || '');
    for (let i = 0; i < 3; i++) {
        const next = cur
            .replace(/&#x([0-9a-f]+);?/gi, (_, hex) => {
                const code = parseInt(hex, 16);
                return Number.isFinite(code) && code >= 0 && code <= 0x10ffff
                    ? String.fromCodePoint(code)
                    : '';
            })
            .replace(/&#0*([0-9]+);?/g, (_, dec) => {
                const code = parseInt(dec, 10);
                return Number.isFinite(code) && code >= 0 && code <= 0x10ffff
                    ? String.fromCodePoint(code)
                    : '';
            })
            .replace(/&colon;?/gi, ':')
            .replace(/&tab;?/gi, '\t')
            .replace(/&newline;?/gi, '\n')
            .replace(/%([0-9a-f]{2})/gi, (_, hex) => String.fromCharCode(parseInt(hex, 16)));
        if (next === cur) break;
        cur = next;
    }
    return cur.replace(/[\u0000-\u0020]+/g, '');
}

function isUnsafeScheme(href) {
    const compact = decodeSchemeObfuscation(href);
    if (UNSAFE_SCHEME_RE.test(compact)) {
        return true;
    }
    if (ANY_SCHEME_RE.test(compact) && !NEW_TAB_SCHEME_RE.test(href)) {
        return true;
    }
    return false;
}

/**
 * Register renderLink on a marked instance ONCE. marked.use() wraps the
 * previous renderer each call, so calling it on every reply would grow a
 * wrapper chain for the life of the page.
 */
export function useLinkRenderer(markedLib) {
    if (!markedLib || typeof markedLib.use !== 'function' || markedLib.__hrLinkRenderer) {
        return;
    }
    markedLib.use({ renderer: { link: renderLink } });
    markedLib.__hrLinkRenderer = true;
}

export function renderLink(tokenOrHref, title, text) {
    const isToken = Boolean(tokenOrHref && typeof tokenOrHref === 'object');
    const rawHref = isToken
        ? (typeof tokenOrHref.href === 'string' ? tokenOrHref.href : '')
        : (typeof tokenOrHref === 'string' ? tokenOrHref : '');
    const rawTitle = isToken
        ? (typeof tokenOrHref.title === 'string' ? tokenOrHref.title : '')
        : (typeof title === 'string' ? title : '');

    let inlineHtml = '';
    if (
        isToken &&
        Array.isArray(tokenOrHref.tokens) &&
        tokenOrHref.tokens.length > 0 &&
        this &&
        this.parser &&
        typeof this.parser.parseInline === 'function'
    ) {
        try {
            const parsed = this.parser.parseInline(tokenOrHref.tokens);
            if (typeof parsed === 'string') {
                inlineHtml = parsed;
            }
        } catch (_) {
            inlineHtml = '';
        }
    }

    const rawText = isToken
        ? (typeof tokenOrHref.text === 'string' ? tokenOrHref.text : '')
        : (typeof text === 'string' ? text : '');
    const plainWords = escapeHtml(rawText || inlineHtml);

    const href = rawHref.replace(/^[\u0000-\u0020]+|[\u0000-\u0020]+$/g, '');
    if (!href || isUnsafeScheme(href)) {
        return plainWords;
    }

    let wordsHtml = '';
    if (inlineHtml.trim()) {
        wordsHtml = inlineHtml;
    } else if (rawText.trim()) {
        wordsHtml = escapeHtml(rawText);
    } else {
        wordsHtml = escapeHtml(href);
    }

    const safeHref = escapeHtml(href);
    const titleAttr = rawTitle ? ` title="${escapeHtml(rawTitle)}"` : '';
    const isExternal = NEW_TAB_SCHEME_RE.test(href);
    const targetAttr = isExternal ? ' target="_blank" rel="noopener noreferrer"' : '';

    return `<a href="${safeHref}"${titleAttr}${targetAttr}>${wordsHtml}</a>`;
}
