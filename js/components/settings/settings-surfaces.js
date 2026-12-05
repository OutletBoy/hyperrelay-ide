/*
 * Bind leftover original settings-tab modules into SETTINGS_REGISTRY
 * surfaces. Lane 1 left window.SettingsSurfaces empty; pf3-parity mounts
 * the old organisms as-is so nothing disappears while lane 2 is built.
 * sf-1: roster + keys are the redesigned card surfaces, not the leftover list.
 * settingslift S6: Behaviour and Advanced draw rows, not the old panels --
 * the review status line, the time-limit note and the two starter-kit rows
 * each paint into the host they are given. The old chat files cleanup is a
 * button row in Chats (settingslift S7, settings-chats.js), not a surface.
 */
'use strict';

import { renderRoster } from './roster-cards.js';
import { renderApiKeys } from './api-keys-surface.js';
import { loadAndRender as renderTailscale } from './settings-tailscale.js';
import { loadAndRender as renderPcVoice } from './settings-pcvoice.js';
import { render as renderCost } from './settings-cost-surface.js';
import { renderShortcuts } from './settings-shortcuts.js';
import { renderReviewStatus } from './settings-review-status.js';

function callRender(fn, container) {
    if (typeof fn !== 'function' || !container) return;
    try {
        var result = fn(container);
        if (result && typeof result.then === 'function') result.catch(function () {});
    } catch (err) { /* original module may not be loaded yet */ }
}

/* The old timeouts panel's one section-wide note, from the panel itself so the
 * words have one home (tool-timeout-settings.js _unboundedNote). */
function renderTimeoutNote(c) {
    var Panel = window.ToolTimeoutSettings;
    if (!Panel || !Panel.prototype || typeof Panel.prototype._unboundedNote !== 'function') return;
    var note = Panel.prototype._unboundedNote.call(null);
    note.className = 'hr-set-note';
    note.setAttribute('data-timeout-note', '1');
    c.appendChild(note);
}

var NO_ENABLED_BOX = Object.freeze({ noEnabledToggle: true });

function surfaces() {
    return {
        'model-providers.roster': function (c) {
            renderRoster(c);
        },
        'model-providers.api-keys': function (c) {
            renderApiKeys(c);
        },
        'behaviour.rules': function (c) {
            // The switch row above says on or off; the panel holds only the text.
            callRender(function (h) { return window.renderRulesEditor(h, NO_ENABLED_BOX); }, c);
        },
        'behaviour.workflows': function (c) {
            callRender(function (h) { return window.renderWorkflowsSection(h, NO_ENABLED_BOX); }, c);
        },
        'behaviour.roles': function (c) {
            callRender(window.renderRolesSection || window.renderRolesViewer, c);
        },
        'behaviour.safety': function (c) {
            callRender(window.renderAgentSafetyEditor, c);
        },
        'behaviour.security': function (c) {
            // The rows above it are the overseer's controls; this is its status.
            renderReviewStatus(c);
        },
        'chat-history.memories': function (c) {
            callRender(window.renderMemoriesEditor, c);
        },
        'chat-history.learning': function (c) {
            callRender(window.renderLearningEditor, c);
        },
        'chat-history.summarizer': function (c) {
            callRender(window.renderSummarizerEditor, c);
        },
        // settingslift S7: the whole shortcut map, searchable in place.
        'appearance.keyboard-shortcuts': function (c) {
            renderShortcuts(c);
        },
        'loop.heartbeat-pins': function (c) {
            callRender(window.renderHeartbeatPinsSection, c);
        },
        'loop.heartbeat-runtime': function (c) {
            callRender(window.renderHeartbeatRuntimeSection, c);
        },
        'advanced.cost': function (c) {
            // settingssave D5: draws into this container, from the Rebuild record.
            return renderCost(c).catch(function () {});
        },
        'integrations.tailscale': function (c) {
            renderTailscale(c);
        },
        'speech.pc-voice': function (c) {
            renderPcVoice(c);
        },
        'advanced.skills': function (c) {
            callRender(window.renderSkillsEditor, c);
        },
        'integrations.plugins': function (c) {
            c.setAttribute('data-coming-later', '1');
        },
        'advanced.mcp': function (c) {
            if (window.McpMarketplace && typeof window.McpMarketplace.render === 'function') {
                callRender(window.McpMarketplace.render.bind(window.McpMarketplace), c);
            }
        },
        'advanced.rag': function (c) {
            callRender(window.renderRagSection, c);
        },
        'advanced.profile-library': function (c) {
            callRender(window.renderIdentityProfilesSection, c);
        },
        'advanced.project-identity': function (c) {
            callRender(window.renderIdentityProjectSection, c);
        },
        'advanced.persona-places': function (c) {
            callRender(window.renderPersonaPlaces, c);   // persona b2: where the files live
        },
        'advanced.soul': function (c) {
            callRender(window.renderLegacySoulSection, c);   // aimakeup b2: the pointer to the Persona part
        },
        'advanced.dreams': function (c) {
            callRender(window.renderIdentityDreamsSection, c);
        },
        'advanced.preset-pinpals': function (c) {
            if (typeof window.renderPresetsTab === 'function') callRender(function (h) {
                return window.renderPresetsTab(h, 'pinpals');
            }, c);
        },
        'advanced.preset-skills': function (c) {
            if (typeof window.renderPresetsTab === 'function') callRender(function (h) {
                return window.renderPresetsTab(h, 'skills');
            }, c);
        },
        'advanced.timeouts': function (c) {
            renderTimeoutNote(c);
        },
        'compaction.context-usage': function (c) {
            c.setAttribute('data-coming-soon', '1');
        },
        'compaction.history': function (c) {
            c.setAttribute('data-coming-soon', '1');
        }
    };
}

var bag = surfaces();
if (typeof window !== 'undefined') {
    window.SettingsSurfaces = Object.assign(window.SettingsSurfaces || {}, bag);
}

export { surfaces };
