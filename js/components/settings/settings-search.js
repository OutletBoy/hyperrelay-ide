/*
 * Settings search -- index is built from the registry, never a sidecar list.
 * Spec section 8; settingslift S1 (spec C12, Revision 2): the count in words,
 * and the "Found by:" line that says which words found a hit.
 */
'use strict';

import { buildSearchIndex, getSetting, SEARCH_ALIASES } from './settings-registry.js';

var CONTEXT_WORDS = 2;

function filterSettings(query) {
    var index = buildSearchIndex();
    var q = String(query || '').trim().toLowerCase();
    if (!q) return index;
    return index.filter(function (h) { return h.haystack.indexOf(q) !== -1; });
}

/* "1 setting matches 'x'." / "4 settings match 'x'." -- the sentence the
 * results line shows and the live region announces. */
function countWords(n) {
    return n === 1 ? '1 setting' : String(n) + ' settings';
}

function summaryText(n, query) {
    var q = String(query || '').trim();
    if (!n) return 'No settings match \'' + q + '\'.';
    return countWords(n) + (n === 1 ? ' matches' : ' match') + ' \'' + q + '\'.';
}

/* The same fields buildSearchIndex joins into the haystack, in the order a
 * person would expect to be told about them: the name first, the hidden
 * words (keywords, aliases) after. */
function searchFields(desc) {
    var fields = [desc.label, desc.description];
    (desc.keywords || []).forEach(function (k) { fields.push(k); });
    if (desc.group && desc.group.label) fields.push(desc.group.label);
    if (desc.control && Array.isArray(desc.control.options)) {
        desc.control.options.forEach(function (o) { if (o && o.label) fields.push(o.label); });
    }
    (SEARCH_ALIASES[desc.section] || []).forEach(function (a) { fields.push(a); });
    return fields.filter(function (f) { return typeof f === 'string' && f; });
}

/* The words around the match, exactly as written (spacing and punctuation
 * kept), at most CONTEXT_WORDS + 1 words either side. */
function snippet(text, at, len) {
    var before = text.slice(0, at);
    var match = text.slice(at, at + len);
    var after = text.slice(at + len);
    var head = /[A-Za-z0-9'-]*$/.exec(before)[0];
    var tail = /^[A-Za-z0-9'-]*/.exec(after)[0];
    match = head + match + tail;
    before = before.slice(0, before.length - head.length);
    after = after.slice(tail.length);
    var lead = before.split(' ');
    var trail = after.split(' ');
    if (lead.length > CONTEXT_WORDS + 1) before = '...' + lead.slice(-(CONTEXT_WORDS + 1)).join(' ');
    if (trail.length > CONTEXT_WORDS + 1) after = trail.slice(0, CONTEXT_WORDS + 1).join(' ') + '...';
    return { before: before, match: match, after: after };
}

/* Which words found this setting: { before, match, after } around the first
 * field that carries the query, or null when nothing does (a derived row). */
function matchContext(id, query) {
    var q = String(query || '').trim().toLowerCase();
    if (!q) return null;
    var desc = getSetting(id);
    if (!desc) return null;
    var fields = searchFields(desc);
    for (var i = 0; i < fields.length; i++) {
        var at = fields[i].toLowerCase().indexOf(q);
        if (at !== -1) return snippet(fields[i], at, q.length);
    }
    return null;
}

const api = {
    filterSettings: filterSettings,
    buildSearchIndex: buildSearchIndex,
    summaryText: summaryText,
    matchContext: matchContext
};

if (typeof window !== 'undefined') {
    window.SettingsSearch = api;
}

export { filterSettings, summaryText, matchContext };
