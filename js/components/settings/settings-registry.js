/*
 * SETTINGS_REGISTRY -- one list of descriptors, two layouts.
 * PF-3 spec sections 3-6; PF-3b decision 1 lifts the six-section cap
 * and adds a group (label + order) on every descriptor.
 * A setting that is not in this array does not render.
 */
'use strict';

import {
    SECTION_IDS,
    SECTIONS,
    GROUPS,
    COMING_WITH_COMPACTION,
    COMING_LATER_COPY,
    COMING_LATER_GROUP,
    findGroup,
    getGroupsForSection
} from './settings-catalog.js';
import { NOT_READ_YET, ctrl, save, d } from './settings-descriptors.js';
import { derivedInputs } from './settings-stores.js';
import { deriveTimeoutSettings, deriveReviewSettings } from './settings-derive.js';
import { CHATS_TO_SHORTCUTS_ROWS } from './settings-rows-chats.js';

// Sub-heading inside the Safety review fold (settingslift S6, mockup v2); the
// review reasons' own heading lives with their derive, in settings-derive.js.
const ALWAYS_ON_HEADING = 'Always on, to keep you safe';

const TAB_ALIASES = Object.freeze({
    security:       { section: 'behaviour', settingId: 'behaviour.overseer-enabled' },
    bypass:         { section: 'behaviour', settingId: 'behaviour.bypass-walls' },
    'bypass-walls': { section: 'behaviour', settingId: 'behaviour.bypass-walls' },
    models:         { section: 'model-providers' },
    customizations: { section: 'behaviour', settingId: 'behaviour.rules' },
    cost:           { section: 'usage-cost', settingId: 'advanced.cost' },
    presets:        { section: 'advanced', settingId: 'advanced.preset-pinpals' }
});

// Extra words settings search matches for a whole section (sf-4): the old
// name and its neighbours still find Routines.
const SEARCH_ALIASES = Object.freeze({
    loop: Object.freeze(['loop', 'heartbeat', 'schedule', 'cron', 'routine'])
});

const SETTINGS_REGISTRY = Object.freeze([
    // -- Model & providers ------------------------------------------------
    // persona-d2: "Your models" first; the old name still finds it.
    d('model-providers.roster', 'model-providers', 'roster', 'Your models',
        'Enable models, pick defaults, and add or edit an agent.',
        { kind: 'surface', control: ctrl('surface'), save: save('agents', ''), bare: true,
            keywords: ['your models', 'roster', 'agent', 'model', 'add', 'default'], searchGroup: 'Models' }),
    // settingslift S4: one heading and no Save bar -- every key change saves
    // itself. persona-d2: folded under the models; a search here opens it.
    d('model-providers.api-keys', 'model-providers', 'api-keys', 'API keys and providers',
        'Your keys, key pools and step-by-step provider setup. One key works for every model from that provider.',
        { kind: 'surface', control: ctrl('surface'), save: save('agents', ''), bare: true,
            keywords: ['api key', 'api', 'key', 'secret', 'key pool', 'set up a provider', 'provider'],
            searchGroup: 'Models' }),
    d('model-providers.web-search-delegate', 'model-providers', 'web-search', 'Web search delegate',
        'Incapable models run search through this agent.',
        { control: ctrl('select'), save: save('config', 'web_search.delegate_agent_id'),
            keywords: ['web', 'search', 'delegate'], searchGroup: 'Models' }),

    // -- Behaviour & permissions -----------------------------------------
    d('behaviour.overseer-enabled', 'behaviour', 'overseer', 'Double-check risky actions',
        'A second model (the overseer) looks at risky actions before they run.',
        { save: save('a3', 'enabled'), defaultValue: true,
            keywords: ['enable overseer review', 'overseer', 'review', 'a3', 'guardrail'], searchGroup: 'Overseer' }),
    d('behaviour.overseer-reviewer', 'behaviour', 'overseer', 'Reviewer',
        'The model that does the checking.',
        { control: ctrl('select'), save: save('a3', 'reviewer'),
            keywords: ['reviewer agent', 'overseer', 'reviewer'], searchGroup: 'Overseer' }),
    d('behaviour.overseer-fallback', 'behaviour', 'overseer', 'Backup reviewer',
        'Used when the main reviewer cannot run.',
        { control: ctrl('select'), save: save('a3', 'fallback'), more: true,
            keywords: ['fallback reviewer', 'overseer', 'fallback'], searchGroup: 'Overseer' }),
    d('behaviour.overseer-sensitivity', 'behaviour', 'overseer', 'How strict',
        'Strict stops to ask you more often.',
        { control: ctrl('segmented', { options: [
            { value: 'standard', label: 'Standard' },
            { value: 'strict', label: 'Strict' }
        ] }), save: save('a3', 'sensitivity'), defaultValue: 'standard',
            keywords: ['review sensitivity', 'overseer', 'sensitivity', 'strict'], searchGroup: 'Overseer' }),
    d('behaviour.assist.web-fetch', 'behaviour', 'overseer', 'Web page fetching',
        'Limits which sites the assistant may fetch pages from.',
        { kind: 'locked', control: ctrl('locked'), more: true, foldHeading: ALWAYS_ON_HEADING,
            keywords: ['assist', 'egress', 'fetch'] }),
    d('behaviour.assist.reach', 'behaviour', 'overseer', 'Work outside your project',
        'Asks before the assistant touches anything outside your project folder.',
        { kind: 'locked', control: ctrl('locked'), more: true,
            keywords: ['reaching outside your project', 'assist', 'reach'] }),
    d('behaviour.assist.child-env', 'behaviour', 'overseer', 'Keys hidden from commands',
        'Keeps your API keys out of the commands the assistant runs.',
        { kind: 'locked', control: ctrl('locked'), more: true,
            keywords: ['api keys hidden from commands', 'assist', 'child', 'keys'] }),
    d('behaviour.assist.shadow-snapshot', 'behaviour', 'overseer', 'Copies before changes',
        'Keeps a copy of a file before HyperRelay changes or deletes it.',
        { kind: 'locked', control: ctrl('locked'), more: true,
            keywords: ['file copies before changes', 'assist', 'shadow', 'snapshot'] }),
    d('behaviour.assist.audit-log', 'behaviour', 'overseer', 'Decision log',
        'Records every decision so you can look at it afterwards.',
        { kind: 'locked', control: ctrl('locked'), more: true,
            keywords: ['assist', 'audit', 'log'] }),
    d('behaviour.floor.secrets', 'behaviour', 'overseer', 'Private files and addresses',
        'Password files, system folders and private-network requests are refused in every mode.',
        { kind: 'locked', control: ctrl('locked'), more: true,
            keywords: ['secrets, system folders', 'floor', 'secrets', 'env'] }),
    d('behaviour.floor.catastrophe', 'behaviour', 'overseer', 'Actions that cannot be undone',
        'Always stop and ask you, even in bypass mode.',
        { kind: 'locked', control: ctrl('locked'), more: true,
            keywords: ['catastrophic actions always ask', 'floor', 'catastrophe'] }),
    // settingslift S6 review B2: only the Stable engine reads tools.terminal_enabled
    // (server/engine/llm_bridge.py); the Rebuild engine does not, so the switch
    // would promise a protection it does not give. Parked, value kept.
    d('behaviour.terminal-tool', 'behaviour', 'tools', 'Let the assistant run terminal commands',
        'This switch does not work yet. Today it does not change what the assistant may run.',
        { save: save('config', 'tools.terminal_enabled'), defaultValue: false,
            comingSoon: NOT_READ_YET.comingSoon, comingSoonLabel: NOT_READ_YET.comingSoonLabel,
            keywords: ['enable terminal tool', 'terminal', 'shell', 'run_terminal', 'tools'], searchGroup: 'Tools' }),
    // toolsfirst S1: read per message by the new engine (stream_request_parser
    // _load_feature_flags); absent or unreadable reads as on.
    d('behaviour.parallel-reads', 'behaviour', 'tools', 'Look at several files at once',
        'When the assistant asks to read or search several things in one step, they run side by side. '
        + 'Off runs them one at a time, which is slower.',
        { save: save('config', 'tools.parallel_reads'), defaultValue: true,
            keywords: ['parallel tool calls', 'parallel reads', 'run reads together', 'concurrent',
                'one at a time', 'speed', 'tools'], searchGroup: 'Tools' }),
    d('behaviour.tool-ceiling-enabled', 'behaviour', 'tools', 'Limit tool use per turn',
        'Stops a runaway task after a set number of steps.',
        { save: save('config', 'feature_flags.agentic_max_ticks_enabled'), defaultValue: false,
            keywords: ['enable tool dispatch ceiling', 'ceiling', 'ticks', 'enable', 'agentic'], searchGroup: 'Safety' }),
    d('behaviour.tool-ceiling', 'behaviour', 'tools', 'Step limit',
        'How many steps one task may take before it stops, from 1 to 200.',
        { control: ctrl('number', { min: 1, max: 200, step: 1, unit: 'steps' }), more: true,
            save: save('config', 'feature_flags.agentic_max_ticks'), defaultValue: 25,
            keywords: ['tool dispatch ceiling', 'ceiling', 'ticks', 'max', 'agentic'], searchGroup: 'Safety' }),
    // settingssave ruling 2: no engine reads this key yet; parked, value kept.
    d('behaviour.tool-ceiling-override', 'behaviour', 'tools', 'Step limit replaces the built-in one',
        'Use your step limit instead of the one HyperRelay ships with.',
        { save: save('config', 'feature_flags.agentic_max_ticks_user_override'), defaultValue: false,
            more: true, comingSoon: NOT_READ_YET.comingSoon, comingSoonLabel: NOT_READ_YET.comingSoonLabel,
            keywords: ['tool ceiling override', 'ceiling', 'override', 'ticks'], searchGroup: 'Safety' }),
    d('behaviour.skill-scan', 'behaviour', 'tools', 'Check skills before they run',
        'A model reads every downloaded or imported skill before it can be used.',
        { save: save('config', 'security.skill_scanning.stage3_llm_review_enabled'), defaultValue: true,
            more: true,
            keywords: ['skill scanning', 'skill', 'scan', 'quarantine'], searchGroup: 'Safety' }),
    d('behaviour.skill-scan-provider', 'behaviour', 'tools', 'Skill checker',
        'Which model checks skills. Automatic picks the first model that has a key.',
        { control: ctrl('select'), save: save('config', 'security.skill_scanning.scan_provider_id'),
            more: true,
            keywords: ['skill scan provider', 'skill', 'scan', 'provider'], searchGroup: 'Safety' }),
    d('behaviour.safety', 'behaviour', 'tools', 'Safety editor',
        'The full list of safety limits in one place, for experienced users.',
        { kind: 'surface', control: ctrl('surface'), save: save('config', 'feature_flags'), more: true,
            keywords: ['safety', 'ticks', 'scan'], searchGroup: 'Safety' }),
    // The one line the old Security panel said that no row says: is review on right now.
    d('behaviour.security', 'behaviour', 'overseer', 'Review status',
        'Whether risky actions are being checked right now, in plain words.',
        { kind: 'surface', control: ctrl('surface'), save: save('a3', ''), bare: true,
            keywords: ['security', 'overseer', 'review'], searchGroup: 'Overseer' }),
    d('behaviour.bypass-walls', 'behaviour', 'bypass-walls', 'What still stops in bypass mode',
        'Even in bypass mode, HyperRelay still refuses these without asking.',
        { kind: 'surface', control: ctrl('surface'), save: save('none', ''), bare: true,
            render: function (container) {
                if (typeof window !== 'undefined' && window.SecurityTab && window.SecurityTab.mountBypassWalls) {
                    return window.SecurityTab.mountBypassWalls(container);
                }
            },
            keywords: ['bypass', 'bypass mode', 'walls', 'stops', 'yolo', 'security', 'secret', 'catastrophic', 'protected', 'outside'],
            searchGroup: 'Safety review' }),
    d('behaviour.rules-enabled', 'behaviour', 'rules-workflows-roles', 'Use project rules',
        'The assistant reads your rules before it acts.',
        { save: save('customizations', 'rules.enabled'), defaultValue: true,
            keywords: ['enable rules', 'rules'], searchGroup: 'Instructions' }),
    d('behaviour.rules', 'behaviour', 'rules-workflows-roles', 'Project rules',
        'Instructions the assistant reads before it acts.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'rules'),
            cardOwnsSave: true,
            keywords: ['rules', 'markdown'], searchGroup: 'Instructions' }),
    // settingslift S6 review B3: only the Stable engine reads workflows.enabled. Parked.
    d('behaviour.workflows-enabled', 'behaviour', 'rules-workflows-roles', 'Use workflows',
        'This switch does not work yet. Today it does not change what the assistant does.',
        { save: save('customizations', 'workflows.enabled'), defaultValue: true,
            comingSoon: NOT_READ_YET.comingSoon, comingSoonLabel: NOT_READ_YET.comingSoonLabel,
            keywords: ['enable workflows', 'workflows'], searchGroup: 'Instructions' }),
    d('behaviour.workflows', 'behaviour', 'rules-workflows-roles', 'Workflows',
        'Step-by-step recipes the assistant can follow.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'workflows'),
            cardOwnsSave: true,
            keywords: ['workflows'], searchGroup: 'Instructions' }),
    d('behaviour.roles', 'behaviour', 'rules-workflows-roles', 'Roles',
        'The jobs a model can do in a chat -- built in, yours and this project\'s. Each is a file to open and edit, '
            + 'with its icon and colour, and a change history.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'roles'),
            ownSave: true,
            keywords: ['roles', 'role', 'personality', 'job', 'file', 'icon', 'colour', 'color', 'history', 'audit'],
            searchGroup: 'Instructions' }),

    // -- Chats, Compaction, Speech, Appearance, Sound, Keyboard shortcuts --
    // (settings-rows-chats.js; order unchanged)
    ...CHATS_TO_SHORTCUTS_ROWS,

    // -- Routines (section id loop) --------------------------------------
    d('loop.heartbeat-enabled', 'loop', 'heartbeat', 'Enable Heartbeat',
        'Run the Heartbeat runtime for the active agent and chat.',
        { ...NOT_READ_YET, save: save('config', 'heartbeat.enabled'), defaultValue: false,
            keywords: ['heartbeat', 'runtime'], searchGroup: 'Heartbeat' }),
    d('loop.heartbeat-dispatch', 'loop', 'heartbeat', 'Dispatch kill switch',
        'Allow Heartbeat to dispatch tasks. Off parks the runtime.',
        { ...NOT_READ_YET, save: save('config', 'heartbeat.task_dispatch_enabled'), defaultValue: true,
            keywords: ['heartbeat', 'dispatch', 'kill'], searchGroup: 'Heartbeat' }),
    d('loop.heartbeat-interval', 'loop', 'heartbeat', 'Interval minutes',
        'Minutes between Heartbeat beats (1-240).',
        { control: ctrl('number', { min: 1, max: 240, unit: 'min' }),
            save: save('config', 'heartbeat.interval_minutes', 400), defaultValue: 30,
            keywords: ['heartbeat', 'interval'], searchGroup: 'Heartbeat' }),
    d('loop.planner-context-mode', 'loop', 'schedule', 'Planner context mode',
        'Light or Full history when the planner thinks.',
        { ...NOT_READ_YET, control: ctrl('select', { options: [
            { value: 'light', label: 'Light' },
            { value: 'full', label: 'Full' }
        ] }), save: save('config', 'heartbeat.planner.context_mode'), defaultValue: 'light',
            keywords: ['planner', 'context', 'light', 'full'], searchGroup: 'Planner' }),
    d('loop.planner-active-hours', 'loop', 'schedule', 'Enable active hours',
        'When off, planner beats may run at any time.',
        { ...NOT_READ_YET, save: save('config', 'heartbeat.planner.active_hours.enabled'), defaultValue: false,
            keywords: ['planner', 'hours'], searchGroup: 'Planner' }),
    d('loop.planner-weekdays', 'loop', 'schedule', 'Allowed weekdays',
        'Planner beats may run only on the selected weekdays when the gate is on.',
        { ...NOT_READ_YET, control: ctrl('action'), save: save('config', 'heartbeat.planner.active_hours.allowed_weekdays'),
            keywords: ['planner', 'weekdays'], searchGroup: 'Planner' }),
    d('loop.planner-start', 'loop', 'schedule', 'Start time',
        'Local time when planner beats may begin running.',
        { ...NOT_READ_YET, control: ctrl('action'), save: save('config', 'heartbeat.planner.active_hours.start_local_time', 400),
            defaultValue: '09:00', keywords: ['planner', 'start'], searchGroup: 'Planner' }),
    d('loop.planner-end', 'loop', 'schedule', 'End time',
        'Local time when planner beats stop running.',
        { ...NOT_READ_YET, control: ctrl('action'), save: save('config', 'heartbeat.planner.active_hours.end_local_time', 400),
            defaultValue: '18:00', keywords: ['planner', 'end'], searchGroup: 'Planner' }),
    d('loop.planner-timezone', 'loop', 'schedule', 'Timezone',
        'Planner active hours use the local server timezone.',
        { ...NOT_READ_YET, kind: 'locked', control: ctrl('locked'),
            save: save('config', 'heartbeat.planner.active_hours.timezone'),
            defaultValue: 'system_local',
            keywords: ['planner', 'timezone'] }),
    d('loop.planner-override-mode', 'loop', 'schedule', 'Override mode',
        'Force the planner onto a named donor agent.',
        { ...NOT_READ_YET, control: ctrl('select'), save: save('config', 'heartbeat.planner.model_override.mode'),
            keywords: ['planner', 'override'], searchGroup: 'Planner' }),
    d('loop.planner-donor', 'loop', 'schedule', 'Donor agent',
        'Roster agent the planner override uses.',
        { ...NOT_READ_YET, control: ctrl('select'), save: save('config', 'heartbeat.planner.model_override.override_agent_id'),
            keywords: ['planner', 'donor'], searchGroup: 'Planner' }),
    d('loop.planner-proactivity', 'loop', 'schedule', 'Enable dream-driven proactivity',
        'Let Dreams nudge the planner into starting work.',
        { ...NOT_READ_YET, save: save('config', 'heartbeat.planner.proactivity.enabled'), defaultValue: false,
            keywords: ['planner', 'proactivity', 'dreams'], searchGroup: 'Planner' }),
    d('loop.heartbeat-pins', 'loop', 'runtime-pins', 'Heartbeat pins',
        'Standing instructions extracted from chat.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'heartbeat.pins'),
            keywords: ['pins', 'heartbeat'], searchGroup: 'Heartbeat' }),
    d('loop.heartbeat-runtime', 'loop', 'runtime-pins', 'Heartbeat runtime',
        'Status card plus start, stop, and force-stop.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'heartbeat.runtime'),
            keywords: ['heartbeat', 'start', 'stop'], searchGroup: 'Heartbeat' }),

    // -- Advanced ---------------------------------------------------------
    // settingssave ruling 2: the Rebuild engine does not read this key yet; parked.
    d('advanced.prompt-version', 'advanced', 'prompt-version', 'Prompt version',
        'Which version of the built-in instructions to use. Try another only if support asks.',
        { control: ctrl('select', { options: [
            { value: 'v1', label: 'v1' },
            { value: 'v1_slim', label: 'v1_slim' },
            { value: 'v2', label: 'v2' }
        ] }), save: save('config', 'feature_flags.prompt_version'), defaultValue: 'v1',
            comingSoon: NOT_READ_YET.comingSoon, comingSoonLabel: NOT_READ_YET.comingSoonLabel,
            keywords: ['prompt', 'version', 'compiler'], searchGroup: 'Prompt' }),
    // The rows are derived from the server (deriveTimeoutSettings); this is the
    // one section-wide word about "No limit" the old panel said, kept as a note.
    d('advanced.timeouts', 'advanced', 'timeouts', 'About No limit',
        'What happens to work that runs with no time limit.',
        { kind: 'surface', control: ctrl('surface'), save: save('timeouts', ''), bare: true,
            keywords: ['timeout', 'ceiling'], searchGroup: 'Timeouts' }),
    d('advanced.preset-pinpals', 'advanced', 'presets', 'Workflow preset',
        'Starting rules for new projects. Replaces the rules file in your project after you confirm.',
        { kind: 'surface', control: ctrl('surface'), save: save('local', 'preset.pinpals'),
            inline: true,
            keywords: ['preset', 'pinpals', 'workflow'], searchGroup: 'Presets' }),
    d('advanced.preset-skills', 'advanced', 'presets', 'Bundled skills',
        'Copy the skills that ship with HyperRelay into this project. Replaces its skills folder after you confirm.',
        { kind: 'surface', control: ctrl('surface'), save: save('local', 'preset.skills'),
            inline: true,
            keywords: ['copy bundled-skills', 'preset', 'skills', 'bundled'], searchGroup: 'Presets' }),
    d('advanced.cost', 'usage-cost', 'cost', 'Cost',
        'Prompt-cache use since HyperRelay last started. Read-only.',
        // Read-only (settingssave D5): no Save/Revert card for a panel that saves nothing.
        { kind: 'surface', control: ctrl('surface'), save: save('local', 'cost'), bare: true,
            defaultValue: false,
            keywords: ['cost', 'cache', 'tokens', 'telemetry'], searchGroup: 'Cost' }),
    // Live guide; the Tailscale name and the phone key are rendered, never stored.
    d('integrations.tailscale', 'integrations', 'tailscale', 'Tailscale setup',
        'Five steps to use HyperRelay from your phone, anywhere, each checked live on this PC.',
        { kind: 'surface', control: ctrl('surface'), save: save('none', ''), bare: true,
            keywords: ['tailscale', 'phone', 'anywhere', 'remote', 'launcher', 'key'] }),
    d('advanced.skills', 'integrations', 'skills', 'Skills',
        'Your skills, the store, and quarantine.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'skills'),
            keywords: ['skills', 'store', 'quarantine'], searchGroup: 'Knowledge' }),
    d('advanced.mcp', 'integrations', 'mcp', 'MCP',
        'Installed servers, marketplace, env vars, start and stop.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'mcp'),
            keywords: ['mcp', 'marketplace', 'servers'], searchGroup: 'Knowledge' }),
    d('advanced.rag', 'integrations', 'rag', 'RAG',
        'Retrieval index and embedding status.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'rag'),
            keywords: ['rag', 'index', 'embed'], searchGroup: 'Knowledge' }),
    d('advanced.rag-enabled', 'integrations', 'rag', 'Enable RAG',
        'Turn retrieval-augmented generation on.',
        { save: save('rag', 'enabled'), defaultValue: false,
            keywords: ['rag', 'enable'], searchGroup: 'Knowledge' }),
    d('advanced.rag-api-key', 'integrations', 'rag', 'RAG API key',
        'OpenAI embedding key. Shown as a fingerprint; Replace to set a new one.',
        { control: ctrl('secret'), save: save('rag', 'openai_api_key'),
            keywords: ['rag', 'openai', 'key', 'secret', 'embed'], searchGroup: 'Knowledge' }),
    d('integrations.plugins', 'integrations', 'coming-later', 'Plugins',
        'Install and manage HyperRelay plugins.',
        { kind: 'surface', comingLater: true, control: ctrl('surface'),
            save: save('local', 'hr.plugins.comingLater'), defaultValue: '',
            keywords: ['plugin', 'extension'] }),
    d('advanced.persona-places', 'agent-identity', 'persona-places', 'Where your personas live',
        'The folders your personas, personalities, roles and prompts live in, each with Open, Show in folder and Copy path.',
        { kind: 'surface', control: ctrl('surface'), save: save('none', ''), bare: true,
            keywords: ['persona', 'personas', 'folder', 'home', 'personalities', 'roles', 'prompts', 'where', 'path', 'hyperrelay'],
            searchGroup: 'Identity' }),
    d('advanced.profile-library', 'agent-identity', 'profile-library', 'Profile library',
        'Reusable SOUL, IDENTITY, and MEMORY bundles.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'profile_library'),
            keywords: ['identity', 'profile', 'soul'], searchGroup: 'Identity' }),
    d('advanced.project-identity', 'agent-identity', 'project-identity', 'Project identity',
        'Workspace-local PROJECT.md editor.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'project_identity'),
            keywords: ['identity', 'project'], searchGroup: 'Identity' }),
    d('advanced.soul', 'agent-identity', 'soul', 'Saved notes',
        'This project\'s saved notes, read before every reply. A model\'s soul moved to its persona, under Your models, Persona.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'soul'),
            keywords: ['saved notes', 'notes', 'facts', 'soul', 'identity'], searchGroup: 'Identity' }),
    d('advanced.dreams', 'agent-identity', 'dreams', 'Dreams',
        'Moved: each model now keeps its own dreams, in its persona, under Your models, Persona. The old file is shown, to copy from.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'dreams'),
            keywords: ['dreams', 'identity'], searchGroup: 'Identity' })
]);

function getSections() {
    return SECTIONS.slice();
}

/* The server rows the derived settings come from: the caller's, else what
 * the stores last loaded (settingssave ruling 1 -- every timeout and every
 * switchable review reason is a row of its own). */
function inputsFor(opts) {
    opts = opts || {};
    var live = null;
    var pick = function (name) {
        if (Array.isArray(opts[name])) return opts[name];
        if (!live) live = derivedInputs();
        return live[name];
    };
    return { timeoutRows: pick('timeoutRows'), reviewGroups: pick('reviewGroups') };
}

/* Put `extra` before the row `anchorId` (after it when `after`), keeping the
 * registry's order everywhere else. */
function spliceRows(rows, extra, anchorId, after) {
    if (!extra.length) return rows;
    for (var i = 0; i < rows.length; i++) {
        if (rows[i].id === anchorId) {
            var at = after ? i + 1 : i;
            return rows.slice(0, at).concat(extra, rows.slice(at));
        }
    }
    return rows.concat(extra);
}

function getSettingsForSection(sectionId, opts) {
    var inputs = inputsFor(opts);
    var rows = SETTINGS_REGISTRY.filter(function (s) { return s.section === sectionId; });
    if (sectionId === 'advanced') {
        // The rows first, then the one note about "No limit".
        rows = spliceRows(rows, deriveTimeoutSettings(inputs.timeoutRows), 'advanced.timeouts', false);
    }
    if (sectionId === 'behaviour') {
        // Inside the fold: backup reviewer, the reasons, then what is always on.
        rows = spliceRows(rows, deriveReviewSettings(inputs.reviewGroups), 'behaviour.overseer-fallback', true);
    }
    return rows.slice().sort(function (a, b) {
        var ao = (a.group && a.group.order != null) ? a.group.order : 0;
        var bo = (b.group && b.group.order != null) ? b.group.order : 0;
        if (ao !== bo) return ao - bo;
        return 0;
    });
}

function getSetting(id) {
    for (var i = 0; i < SETTINGS_REGISTRY.length; i++) {
        if (SETTINGS_REGISTRY[i].id === id) return SETTINGS_REGISTRY[i];
    }
    // A derived row (a time limit, a review reason) is found in what the server sent.
    if (/^(advanced\.timeout|behaviour\.review)\./.test(String(id))) {
        var inputs = inputsFor();
        var derived = deriveTimeoutSettings(inputs.timeoutRows)
            .concat(deriveReviewSettings(inputs.reviewGroups));
        for (var j = 0; j < derived.length; j++) {
            if (derived[j].id === id) return derived[j];
        }
    }
    return null;
}

function buildSearchIndex() {
    // Every time limit and review reason is findable by name, like any row.
    var inputs = inputsFor();
    return SETTINGS_REGISTRY.concat(deriveTimeoutSettings(inputs.timeoutRows),
        deriveReviewSettings(inputs.reviewGroups)).map(function (s) {
        var section = null;
        for (var i = 0; i < SECTIONS.length; i++) {
            if (SECTIONS[i].id === s.section) { section = SECTIONS[i]; break; }
        }
        var optionLabels = [];
        if (s.control && Array.isArray(s.control.options)) {
            s.control.options.forEach(function (o) {
                if (o && o.label) optionLabels.push(o.label);
            });
        }
        var groupLabel = (s.group && s.group.label) || '';
        var sectionLabel = section ? section.label : '';
        var path = sectionLabel + ' > ' + groupLabel + ' > ' + s.label;
        var haystack = [
            s.label,
            s.description,
            (s.keywords || []).join(' '),
            sectionLabel,
            groupLabel,
            path,
            optionLabels.join(' '),
            (SEARCH_ALIASES[s.section] || []).join(' ')
        ].join(' ').toLowerCase();
        return {
            id: s.id,
            haystack: haystack,
            sectionId: s.section,
            label: s.label,
            description: s.description,
            path: path
        };
    });
}

function hasDefaultValue(s) {
    return Object.prototype.hasOwnProperty.call(s, 'defaultValue')
        && s.defaultValue !== undefined
        && s.defaultValue !== null;
}

function getResettableSettings(sectionId, opts) {
    return getSettingsForSection(sectionId, opts).filter(function (s) {
        // A shelved or not-yet-read value is kept as-is: Reset never touches it.
        return s.kind === 'row' && hasDefaultValue(s) && !s.comingLater && !s.comingSoon;
    });
}

function getAllSettingIds(opts) {
    opts = opts || {};
    var ids = SETTINGS_REGISTRY.map(function (s) { return s.id; });
    deriveTimeoutSettings(opts.timeoutRows || []).forEach(function (s) { ids.push(s.id); });
    deriveReviewSettings(opts.reviewGroups || []).forEach(function (s) { ids.push(s.id); });
    return ids;
}

const api = {
    SECTION_IDS: SECTION_IDS,
    SECTIONS: SECTIONS,
    GROUPS: GROUPS,
    TAB_ALIASES: TAB_ALIASES,
    SEARCH_ALIASES: SEARCH_ALIASES,
    SETTINGS_REGISTRY: SETTINGS_REGISTRY,
    COMING_WITH_COMPACTION: COMING_WITH_COMPACTION,
    COMING_LATER_COPY: COMING_LATER_COPY,
    COMING_LATER_GROUP: COMING_LATER_GROUP,
    getSections: getSections,
    getGroupsForSection: getGroupsForSection,
    findGroup: findGroup,
    getSettingsForSection: getSettingsForSection,
    getSetting: getSetting,
    buildSearchIndex: buildSearchIndex,
    getResettableSettings: getResettableSettings,
    deriveTimeoutSettings: deriveTimeoutSettings,
    deriveReviewSettings: deriveReviewSettings,
    getAllSettingIds: getAllSettingIds
};

if (typeof window !== 'undefined') {
    window.SettingsRegistry = api;
}

export {
    SECTION_IDS,
    SECTIONS,
    GROUPS,
    TAB_ALIASES,
    SEARCH_ALIASES,
    SETTINGS_REGISTRY,
    COMING_WITH_COMPACTION,
    COMING_LATER_COPY,
    COMING_LATER_GROUP,
    getSections,
    getGroupsForSection,
    findGroup,
    getSettingsForSection,
    getSetting,
    buildSearchIndex,
    getResettableSettings,
    deriveTimeoutSettings,
    deriveReviewSettings,
    getAllSettingIds
};
