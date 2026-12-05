/**
 * HyperRelay Core Utilities
 * Helper functions for text processing, IDs, and timing.
 */

/**
 * Escapes HTML characters to prevent XSS.
 * @param {string} text 
 * @returns {string} Escaped text
 */
export function escapeHtml(text) {
    if (!text) return '';
    return String(text)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

/**
 * Escapes HTML specifically for Diff View logic (subset of chars)
 * @param {string} text 
 * @returns {string}
 */
export function escapeHtmlForDiff(text) {
    if (!text) return '';
    return String(text)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
}

/**
 * Generates a unique ID for a widget instance.
 * @param {string} type - 'tool', 'patch', 'file'
 * @param {string} messageId 
 * @param {string} path 
 * @returns {string} unique ID
 */
export function generateWidgetId(type, messageId, path) {
    // Hash path to simple string to avoid special char issues in IDs
    let hash = 0;
    if (path.length === 0) return hash;
    for (let i = 0; i < path.length; i++) {
        const char = path.charCodeAt(i);
        hash = ((hash << 5) - hash) + char;
        hash = hash & hash; // Convert to 32bit integer
    }
    const cleanPathHash = Math.abs(hash).toString(16);
    return `widget-${type}-${messageId}-${cleanPathHash}`;
}

/**
 * Debounces a function call.
 * @param {Function} func 
 * @param {number} wait 
 * @returns {Function}
 */
export function debounce(func, wait) {
    let timeout;
    return function executedFunction(...args) {
        const later = () => {
            clearTimeout(timeout);
            func(...args);
        };
        clearTimeout(timeout);
        timeout = setTimeout(later, wait);
    };
}

/**
 * Formats a byte size into human readable string.
 * @param {number} bytes 
 * @returns {string} e.g., "1.5 MB"
 */
/**
 * Wraps @filename.ext patterns in HTML with clickable at-mention spans.
 * Applied after escapeHtml so the input contains no raw HTML tags.
 * @param {string} html - HTML-escaped text
 * @returns {string} HTML with @mentions wrapped in .at-mention-link spans
 */
export function wrapAtMentions(html) {
    return html.replace(/@([\w\-./\\]+\.\w+)/g,
        '<span class="at-mention-link" data-file="$1">@$1</span>');
}

export function formatBytes(bytes, decimals = 2) {
    if (!+bytes) return '0 Bytes';

    const k = 1024;
    const dm = decimals < 0 ? 0 : decimals;
    const sizes = ['Bytes', 'KB', 'MB', 'GB', 'TB', 'PB', 'EB', 'ZB', 'YB'];

    const i = Math.floor(Math.log(bytes) / Math.log(k));

    return `${parseFloat((bytes / Math.pow(k, i)).toFixed(dm))} ${sizes[i]}`;
}
