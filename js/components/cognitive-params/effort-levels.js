/**
 * cognitive-params/effort-levels.js -- Profile-driven effort option helpers.
 *
 * Extracted from cognitive-params.js (reasonday-d3 fix 2) to keep the main
 * component well below the 700-line shipping limit while rendering each
 * model's exact profile effort_levels and effort_default.
 */

const EFFORT_TIERS = [
    { value: 'none',    label: 'NONE',       sub: 'fastest reply; no extra thinking' },
    { value: 'minimal', label: 'MINIMAL',    sub: 'lightest thinking; quick reply' },
    { value: 'low',     label: 'LOW',        sub: 'fastest path; minimal extra reasoning' },
    { value: 'medium',  label: 'MEDIUM',     sub: 'balanced speed and depth' },
    { value: 'high',    label: 'HIGH',       sub: 'deeper analysis; slower' },
    { value: 'xhigh',   label: 'EXTRA HIGH', sub: 'extended deep reasoning' },
    { value: 'max',     label: 'MAX',        sub: 'deepest reasoning this model offers' },
];

const LEGACY_TIERS = ['low', 'medium', 'high', 'max'];

function escapeEffortText(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function resolveOfferedEffortLevels(capability) {
    if (!capability || !capability.supports_reasoning_effort) return [];
    if (Array.isArray(capability.effort_levels)) {
        const clean = capability.effort_levels
            .map((v) => String(v == null ? '' : v).trim().toLowerCase())
            .filter(Boolean);
        if (clean.length === 0 || (clean.length === 1 && clean[0] === 'none')) {
            return [];
        }
        return clean;
    }
    return capability.is_max_effort_capable ? LEGACY_TIERS.slice() : ['low', 'medium', 'high'];
}

function resolveDefaultEffort(levels, statedDefault) {
    if (!Array.isArray(levels) || levels.length === 0) return '';
    const want = String(statedDefault == null ? '' : statedDefault).trim().toLowerCase();
    if (want && levels.includes(want)) return want;
    if (levels.includes('medium')) return 'medium';
    if (levels.includes('high')) return 'high';
    return levels[levels.length - 1];
}

function resolveSelectedEffort(levels, savedEffort, defaultEffort) {
    if (!Array.isArray(levels) || levels.length === 0) return '';
    const fallback = resolveDefaultEffort(levels, defaultEffort);
    const asked = String(savedEffort == null ? '' : savedEffort).trim().toLowerCase();
    return (asked && levels.includes(asked)) ? asked : fallback;
}

function describeEffortTier(value, isDefault) {
    const raw = String(value == null ? '' : value).trim().toLowerCase();
    const known = EFFORT_TIERS.find((t) => t.value === raw);
    const label = known ? known.label : raw;
    const baseSub = known ? known.sub : 'custom reasoning depth';
    const sub = isDefault ? `${baseSub} (default)` : baseSub;
    return { value: raw, label, sub };
}

function renderEffortDropdown(currentEffort, levelsOrMax, defaultEffort = '') {
    const profileMode = Array.isArray(levelsOrMax);
    const levels = profileMode ? levelsOrMax : LEGACY_TIERS;
    const isMaxCapable = profileMode ? true : !!levelsOrMax;
    const def = profileMode ? resolveDefaultEffort(levels, defaultEffort) : '';
    const selected = profileMode
        ? resolveSelectedEffort(levels, currentEffort, def)
        : String(currentEffort || 'medium').trim().toLowerCase();

    const optionsHtml = levels.map((val) => {
        const isDefault = profileMode && val === def;
        const info = describeEffortTier(val, isDefault);
        const isSelected = info.value === selected;
        const isDisabled = !profileMode && info.value === 'max' && !isMaxCapable;
        const disabledClass = isDisabled ? ' cog-effort-option--disabled' : '';
        const tooltip = isDisabled
            ? '<span class="cog-effort-tooltip">Not available on this model</span>'
            : '';
        const defaultAttr = isDefault ? ' data-default="true"' : '';
        return `
            <li class="cog-effort-option${disabledClass}"
                role="option"
                data-value="${escapeEffortText(info.value)}"${defaultAttr}
                aria-selected="${isSelected ? 'true' : 'false'}"
                aria-disabled="${isDisabled ? 'true' : 'false'}">
                <span class="cog-effort-option-label">${escapeEffortText(info.label)}</span>
                <span class="cog-effort-option-sublabel">${escapeEffortText(info.sub)}</span>
                ${tooltip}
            </li>`;
    }).join('');

    const selInfo = levels.includes(selected) ? describeEffortTier(selected, false) : { label: 'MEDIUM' };
    return `
        <div class="cog-effort-listbox" data-open="false">
            <button type="button"
                    class="cog-effort-trigger"
                    role="combobox"
                    aria-haspopup="listbox"
                    aria-expanded="false"
                    data-cog-effort-trigger>
                <span class="cog-effort-trigger-label" data-cog-effort-trigger-label>${escapeEffortText(selInfo.label)}</span>
                <i class="cog-effort-trigger-caret fa-solid fa-chevron-down" aria-hidden="true"></i>
            </button>
            <ul class="cog-effort-options"
                role="listbox"
                aria-label="Reasoning effort tier"
                data-cog-effort-options>
                ${optionsHtml}
            </ul>
        </div>`;
}

export {
    EFFORT_TIERS,
    describeEffortTier,
    renderEffortDropdown,
    resolveDefaultEffort,
    resolveOfferedEffortLevels,
    resolveSelectedEffort,
};
