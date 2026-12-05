/**
 * cognitive-params/styles-injector.js -- Idempotent stylesheet linker for
 * the cognitive-parameters component.
 *
 * Single-source-of-truth: the canonical styles live in
 *   js/components/cognitive-params.css
 * which is the human authoring source. This injector adds a single
 * <link rel="stylesheet"> element to <head> on first invocation so the
 * component does not require an edit to index.html to ship; the linker
 * is idempotent and safe to call from every mount.
 *
 * FIX (SB-5.23 Task 2 fix, Defect 2): the previous revision embedded the
 * full CSS as an inline string and injected it as a <style> element. The
 * .css file existed in parallel but was never referenced by index.html,
 * which meant the .css file was effectively dead code at runtime and any
 * future edits to it would silently no-op. Switching to <link>-based
 * injection eliminates the dual-source hazard: the .css file is now the
 * sole runtime source, and this module is a thin idempotent shim.
 *
 * Split out of cognitive-params.js to keep that module under the §9
 * anti-monolith soft limit. Side-effect-only export.
 */

const LINK_ELEMENT_ID = 'cognitive-params-stylesheet-link';
const STYLESHEET_HREF = 'js/components/cognitive-params.css';

function ensureCogParamsStyles() {
    if (typeof document === 'undefined' || !document.head) return;
    // Idempotency: skip if the link element was already inserted by a prior
    // mount in this page lifecycle.
    if (document.getElementById && document.getElementById(LINK_ELEMENT_ID)) return;
    // Belt-and-suspenders: also bail if any other code path has already
    // linked the same stylesheet (e.g. a future static <link> in
    // index.html). Some test environments do not implement
    // document.querySelector, so guard the call.
    if (typeof document.querySelector === 'function') {
        const existing = document.querySelector(`link[rel="stylesheet"][href="${STYLESHEET_HREF}"]`);
        if (existing) return;
    }
    const link = document.createElement('link');
    if (link && typeof link.setAttribute === 'function') {
        link.id = LINK_ELEMENT_ID;
        link.setAttribute('rel', 'stylesheet');
        link.setAttribute('href', STYLESHEET_HREF);
        document.head.appendChild(link);
    }
}

export { ensureCogParamsStyles, LINK_ELEMENT_ID, STYLESHEET_HREF };
