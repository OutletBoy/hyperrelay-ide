// js/services/mode-catalogue.js
// Sprint 12.7 S1 -- single source of truth for the interaction-mode roster.
// Supersedes the duplicated MODES arrays previously in interaction-mode.js
// and the (now deleted) interaction-mode-dropdown.js.
//
// MODE-RENAME PASS (ADR-059 decisions 1+2, 2026-07-20): every mode carries
// benefit-named DISPLAY metadata -- display_name (what the USER GETS, not the
// mechanism), group ('talk' | 'build' | 'autonomous'), and a one-line plain-
// benefit subtitle. The picker renders the modes in THREE labeled groups
// (renderModeList). DISPLAY LAYER ONLY: the engine mode ids on the wire, the
// server, shortcuts, and persistence are UNTOUCHED.
//
// ALIAS TRAP (BINDING): the FRONTEND wire/state id is 'semiauto' (no underscore
// -- bootstrap/state/interaction-mode/auto-pilot + the ack key all use it); the
// backend aliases it to canonical 'semi_auto' (mode_policy.py _LEGACY_ALIASES).
// The catalogue KEYS stay the FRONTEND ids -- renaming the 'semiauto' key would
// break the wire the S1/F* tripwires protect. `canonical` records the
// mode_policy id for reference only; the `id` on the wire is the frontend token.
//
// heartbeat is PARKED (rendered:false): it carries lookup metadata for
// completeness but is kept OUT of the picker render (LA 2026-07-15 inert-mode
// ruling; un-parking is a later heartbeat-unlock slice per ADR-059, never a
// rename side-effect). orchestra is RETIRED (LA 2026-07-20, a dead early loops
// experiment): NO catalogue metadata; de-listed everywhere. The wider orchestra
// subsystem removal is owned by a banked cleanup slice, not this file.

(function () {
    'use strict';

    // ADR-059 group one-liners: the group-level plain-benefit hint (the per-mode
    // subtitle sits below each row). Order here IS the group render order, and it
    // mirrors the one-axis truth of ADR-058: Talk cannot change anything; Build
    // keeps the human in the loop; Autonomous works while the user supervises.
    var GROUPS = [
        { key: 'talk',       label: 'Talk',       hint: "can't change anything" },
        { key: 'build',      label: 'Build',      hint: "you're in the loop" },
        { key: 'autonomous', label: 'Autonomous', hint: 'it works, you supervise' }
    ];

    // Order IS the picker render order (top to bottom, grouped). bypass stays LAST
    // (the terminal danger escalation lives at the bottom -- F3 tripwire). heartbeat
    // carries rendered:false -- present for lookup, absent from the render (parked).
    var MODES = [
        { id: 'strict_chat', canonical: 'strict_chat', glyph: '🔇', group: 'talk',
          display_name: 'Pure Chat',
          subtitle: 'Pure conversation; no tools, web, or file access.' },
        { id: 'web_chat', canonical: 'web_chat', glyph: '🌐', group: 'talk',
          display_name: 'Web Chat',
          subtitle: 'Adds web search and image generation; still no file access.' },
        { id: 'chat', canonical: 'chat', glyph: '💬', group: 'talk',
          display_name: 'Codebase Chat',
          subtitle: 'Reads your codebase and the web to answer; changes nothing.' },
        { id: 'plan', canonical: 'plan', glyph: '📋', group: 'build',
          display_name: 'Planning',
          subtitle: 'Reads and drafts an implementation plan; writes no code.' },
        { id: 'code', canonical: 'code', glyph: '🔧', group: 'build',
          display_name: 'Ask First',
          subtitle: 'Proposes every edit and command for your approval.' },
        { id: 'semiauto', canonical: 'semi_auto', glyph: '✏️', group: 'build',
          display_name: 'Auto-Edit',
          subtitle: 'Edits apply automatically; commands and customizations still ask.' },
        { id: 'auto', canonical: 'auto', glyph: '⚡', group: 'autonomous',
          display_name: 'Full Auto',
          subtitle: 'Edits and commands run automatically; dangerous actions still ask.' },
        // PARKED (rendered:false) -- lookup metadata only; kept OUT of the render.
        { id: 'heartbeat', canonical: 'heartbeat', glyph: '💓', group: 'autonomous',
          display_name: 'Heartbeat', rendered: false,
          subtitle: 'Works unattended on a recurring beat.' },
        { id: 'bypass', canonical: 'bypass', glyph: '⛔', group: 'autonomous',
          display_name: 'Bypass',
          subtitle: 'Runs without stopping for approvals; catastrophic actions stay blocked.' }
    ];

    // The rendered roster (parked modes excluded) -- order IS the picker order and
    // MUST match the DOM order of .mch-mode-item so the hub's focus index aligns.
    function getModes() {
        return MODES.filter(function (m) { return m.rendered !== false; });
    }

    // Lookup by FRONTEND id across ALL modes (INCLUDING parked) -- the ONE place
    // every rendering surface resolves a mode's display metadata (name/glyph/subtitle).
    function getMode(id) {
        for (var i = 0; i < MODES.length; i++) {
            if (MODES[i].id === id) return MODES[i];
        }
        return null;
    }

    // Returns the inner HTML for the mode-section listbox: THREE labeled groups,
    // each a role="group" carrying an eyebrow head (group name + benefit hint)
    // followed by its role="option" rows (glyph + display name + subtitle). The
    // caller owns the <div role="listbox"> wrapper. `currentMode` marks the active
    // row. A mode is rendered by its FRONTEND id (data-mode-id) -- the wire contract.
    // display_name/subtitle/group labels are authored constants (never user input),
    // so no escaping is applied -- matching the pre-rename trust model.
    function renderModeList(currentMode) {
        var rendered = getModes();
        var html = '';
        var idx = 0;
        for (var g = 0; g < GROUPS.length; g++) {
            var grp = GROUPS[g];
            var members = rendered.filter(function (m) { return m.group === grp.key; });
            if (!members.length) continue;
            html += '<div class="mch-mode-group" role="group" aria-label="' + grp.label + '">' +
                '<div class="mch-group-head">' +
                    '<span class="mch-group-name">' + grp.label + '</span>' +
                    '<span class="mch-group-hint">' + grp.hint + '</span>' +
                '</div>';
            for (var i = 0; i < members.length; i++) {
                var m = members[i];
                var active = (m.id === currentMode);
                html += '<div class="mch-mode-item' + (active ? ' active' : '') + '"' +
                    ' role="option" data-mode-id="' + m.id + '" data-mode-index="' + idx + '"' +
                    ' aria-selected="' + (active ? 'true' : 'false') + '" tabindex="-1">' +
                    '<span class="mch-mode-glyph" aria-hidden="true">' + m.glyph + '</span>' +
                    '<span class="mch-mode-text">' +
                        '<span class="mch-mode-label">' + m.display_name + '</span>' +
                        '<span class="mch-mode-subtitle">' + m.subtitle + '</span>' +
                    '</span>' +
                    '</div>';
                idx++;
            }
            html += '</div>';
        }
        return html;
    }

    window.ModeCatalogue = { getModes: getModes, getMode: getMode, renderModeList: renderModeList };
})();
