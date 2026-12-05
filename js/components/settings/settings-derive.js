/*
 * Rows derived from the server, not typed into SETTINGS_REGISTRY: one row per
 * server time limit (GET /api/timeouts) and one per safety review reason
 * (the A3 review groups). Split from settings-registry.js (settingslift S6
 * review, size); the registry re-exports both functions unchanged.
 */
'use strict';

import { ctrl, save, d } from './settings-descriptors.js';

// Sub-heading inside the Safety review fold (settingslift S6, mockup v2).
const REVIEW_REASONS_HEADING = 'Reasons an action gets reviewed';

/* One row per server timeout (settingssave ruling 1). The shipped default is
 * the row's default, so Changed and Reset work as on any row; the tier-2 rows
 * (background and network waits) sit under More options, as the old panel
 * kept them under its own disclosure. */
function deriveTimeoutSettings(serverRows) {
    return (serverRows || []).map(function (row) {
        var help = row.help_text || '';
        var extra = {
            keywords: ['timeout', 'time limit', 'seconds', row.key],
            control: ctrl('number', { min: 1, step: 1, unit: 'seconds' }),
            save: save('timeouts', row.key),
            noLimit: true,
            searchGroup: 'Time limits'
        };
        if (row.default_seconds != null) {
            extra.defaultValue = row.default_seconds;
            help = (help ? help + ' ' : '') + 'The default is ' + row.default_seconds + ' seconds.';
        }
        if (row.tier != null && row.tier !== 1) extra.more = true;
        return d('advanced.timeout.' + row.key, 'advanced', 'timeouts', row.label || row.key, help, extra);
    });
}

function deriveReviewSettings(groups) {
    return (groups || []).map(function (row) {
        return d(
            'behaviour.review.' + row.group_id,
            'behaviour',
            'overseer',
            row.label || row.group_id,
            row.description || 'One reason an action gets reviewed.',
            {
                keywords: ['review', 'overseer', 'reason', row.group_id],
                control: ctrl('toggle'),
                save: save('a3', row.group_id),
                defaultValue: true,
                more: true,
                foldHeading: REVIEW_REASONS_HEADING,
                rowAttrs: { 'data-security-class-row': row.group_id },
                searchGroup: 'Safety review'
            }
        );
    });
}

export { deriveTimeoutSettings, deriveReviewSettings };
