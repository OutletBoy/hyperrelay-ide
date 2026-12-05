/*
 * PF-3 lane 1: SETTINGS_REGISTRY is the one list (spec sections 3-6).
 *
 * Run: node --test tests/settings_redesign/test_settings_registry.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

const ROOT = path.join(__dirname, '..', '..');
const REG_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-registry.js');

async function loadRegistry() {
    assert.ok(fs.existsSync(REG_PATH),
        'js/components/settings/settings-registry.js is missing; there is no one list of settings');
    return import(pathToFileURL(REG_PATH).href + '?t=' + Date.now());
}

/* Spec section 4 census, static ids only. Derived timeout/review ids are
 * planted through the derive helpers, not typed here. */
const CENSUS_IDS = [
    'model-providers.roster',
    'model-providers.api-keys',
    'model-providers.web-search-delegate',
    'behaviour.overseer-enabled',
    'behaviour.overseer-reviewer',
    'behaviour.overseer-fallback',
    'behaviour.overseer-sensitivity',
    'behaviour.assist.web-fetch',
    'behaviour.assist.reach',
    'behaviour.assist.child-env',
    'behaviour.assist.shadow-snapshot',
    'behaviour.assist.audit-log',
    'behaviour.floor.secrets',
    'behaviour.floor.catastrophe',
    'behaviour.terminal-tool',
    'behaviour.tool-ceiling',
    'behaviour.tool-ceiling-enabled',
    'behaviour.tool-ceiling-override',
    'behaviour.skill-scan',
    'behaviour.skill-scan-provider',
    'behaviour.rules-enabled',
    'behaviour.rules',
    'behaviour.workflows-enabled',
    'behaviour.workflows',
    'behaviour.roles',
    'chat-history.summarizer-enabled',
    'chat-history.memories',
    'chat-history.learning',
    'chat-history.storage-cleanup',
    'appearance.audio-notifications',
    'appearance.keyboard-shortcuts',
    'loop.heartbeat-enabled',
    'loop.heartbeat-dispatch',
    'loop.heartbeat-interval',
    'loop.planner-context-mode',
    'loop.planner-active-hours',
    'loop.planner-weekdays',
    'loop.planner-start',
    'loop.planner-end',
    'loop.planner-timezone',
    'loop.planner-override-mode',
    'loop.planner-donor',
    'loop.planner-proactivity',
    'loop.heartbeat-pins',
    'loop.heartbeat-runtime',
    'advanced.prompt-version',
    'advanced.preset-pinpals',
    'advanced.preset-skills',
    'advanced.cost',
    'advanced.skills',
    'advanced.mcp',
    'advanced.rag',
    'advanced.rag-enabled',
    'advanced.rag-api-key',
    'advanced.profile-library',
    'advanced.project-identity',
    'advanced.soul',
    'advanced.dreams'
];

const SECTION_ORDER = [
    'model-providers',
    'behaviour',
    'chat-history',
    'compaction',
    'speech',
    'appearance',
    'sound',
    'shortcuts',
    'loop',
    'integrations',
    'agent-identity',
    'usage-cost',
    'advanced'
];

test('the settings registry is the one list of descriptors', async () => {
    const reg = await loadRegistry();
    assert.ok(Array.isArray(reg.SETTINGS_REGISTRY), 'SETTINGS_REGISTRY is not an array');
    assert.ok(Object.isFrozen(reg.SECTION_IDS), 'SECTION_IDS is not frozen');
    assert.deepEqual([...reg.SECTION_IDS], SECTION_ORDER);
    const sections = reg.getSections();
    assert.equal(sections.length, 13);  // S7: + Sound & notifications, Keyboard shortcuts
    assert.equal(sections[0].id, 'model-providers');
    assert.equal(sections[0].label, 'Model & providers');
    assert.equal(sections[3].id, 'compaction');
    assert.equal(sections[3].label, 'Compaction');
    assert.equal(sections[4].id, 'speech');
    assert.equal(sections[9].id, 'integrations');
});

test('every census id from spec section 4 is in the registry', async () => {
    const reg = await loadRegistry();
    const ids = new Set(reg.SETTINGS_REGISTRY.map((s) => s.id));
    for (const id of CENSUS_IDS) {
        assert.ok(ids.has(id), 'census id missing from SETTINGS_REGISTRY: ' + id);
    }
});

test('registry ids are unique', async () => {
    const reg = await loadRegistry();
    const ids = reg.SETTINGS_REGISTRY.map((s) => s.id);
    assert.equal(ids.length, new Set(ids).size, 'SETTINGS_REGISTRY has duplicate ids');
});

test('getSetting returns the descriptor and getSettingsForSection filters by section', async () => {
    const reg = await loadRegistry();
    const audio = reg.getSetting('appearance.audio-notifications');
    assert.ok(audio, 'appearance.audio-notifications is missing');
    // settingslift S7 (LA, 2026-09-23): the sound row moved to Sound & notifications.
    assert.equal(audio.section, 'sound');
    assert.equal(audio.kind, 'row');
    const appearance = reg.getSettingsForSection('sound');
    assert.ok(appearance.some((s) => s.id === 'appearance.audio-notifications'));
    assert.equal(appearance.some((s) => s.section !== 'sound'), false);
    assert.equal(reg.getSetting('does-not-exist'), null);
});

test('session controls owned elsewhere are not registered', async () => {
    const reg = await loadRegistry();
    const blob = JSON.stringify(reg.SETTINGS_REGISTRY.map((s) => s.id));
    assert.equal(/interaction.mode|strict_chat|full.auto/.test(blob), false,
        'Settings grew a second mode list; PF-1 owns Mode');
    assert.equal(reg.getSetting('overtime.auto-approve'), null,
        'Over Time auto-approve is not a setting in this spec');
});

test('the Models-tab overseer pointer is not a registered setting', async () => {
    const reg = await loadRegistry();
    const ids = reg.SETTINGS_REGISTRY.map((s) => s.id);
    assert.equal(ids.includes('model-providers.overseer-pointer'), false);
    assert.ok(reg.getSetting('behaviour.overseer-enabled'),
        'search for overseer must land on behaviour.overseer-enabled');
});

test('tool ceiling has one home in Behaviour, not a second Models-tab id', async () => {
    const reg = await loadRegistry();
    const ceiling = reg.getSetting('behaviour.tool-ceiling');
    const override = reg.getSetting('behaviour.tool-ceiling-override');
    assert.ok(ceiling, 'behaviour.tool-ceiling missing');
    assert.ok(override, 'behaviour.tool-ceiling-override missing');
    const ids = reg.SETTINGS_REGISTRY.map((s) => s.id);
    assert.equal(ids.filter((id) => /tool-ceiling|max-ticks|max_ticks/.test(id)).length, 3,
        'tool ceiling leaked a second registry id');
});

test('TAB_ALIASES point at live sections and optional setting ids', async () => {
    const reg = await loadRegistry();
    const expected = {
        security: { section: 'behaviour', settingId: 'behaviour.overseer-enabled' },
        models: { section: 'model-providers' },
        customizations: { section: 'behaviour', settingId: 'behaviour.rules' },
        cost: { section: 'usage-cost', settingId: 'advanced.cost' },
        presets: { section: 'advanced', settingId: 'advanced.preset-pinpals' }
    };
    for (const [tab, alias] of Object.entries(expected)) {
        const got = reg.TAB_ALIASES[tab];
        assert.ok(got, 'TAB_ALIASES missing tab: ' + tab);
        assert.equal(got.section, alias.section);
        assert.ok(reg.SECTION_IDS.includes(got.section),
            'alias section is not live: ' + tab);
        if (alias.settingId) {
            assert.equal(got.settingId, alias.settingId);
            assert.ok(reg.getSetting(got.settingId),
                'alias settingId is not live: ' + tab + ' -> ' + got.settingId);
        }
    }
});

test('buildSearchIndex concatenates label, description, keywords, and section label', async () => {
    const reg = await loadRegistry();
    const index = reg.buildSearchIndex();
    const audio = index.find((h) => h.id === 'appearance.audio-notifications');
    assert.ok(audio, 'search index dropped appearance.audio-notifications');
    assert.match(audio.haystack, /sound on ai response/i);
    assert.match(audio.haystack, /chime/i);
    // settingslift S7 (LA, 2026-09-23): moved to Sound & notifications, label says what it does.
    assert.match(audio.haystack, /sound & notifications/i);
    assert.equal(audio.sectionId, 'sound');
    assert.equal(audio.label, 'Play a sound when a reply is ready');
});

test('search index matches a description that is not in the label', async () => {
    const reg = await loadRegistry();
    const index = reg.buildSearchIndex();
    const audio = index.find((h) => h.id === 'appearance.audio-notifications');
    assert.ok(audio.description.toLowerCase().includes('chime'));
    assert.equal(audio.label.toLowerCase().includes('chime'), false,
        'this test needs a description-only token; the label now contains it');
    assert.ok(audio.haystack.includes(audio.description.toLowerCase()));
});

test('getResettableSettings keeps rows with a defaultValue', async () => {
    const reg = await loadRegistry();
    const resettable = reg.getResettableSettings('sound');  // S7: moved
    assert.ok(resettable.some((s) => s.id === 'appearance.audio-notifications'),
        'Sound & notifications Reset would miss audio-notifications');
});

test('getResettableSettings excludes a surface even when it has a defaultValue', async () => {
    const reg = await loadRegistry();
    const cost = reg.getSetting('advanced.cost');
    assert.equal(cost.kind, 'surface');
    const resettable = reg.getResettableSettings('advanced');
    assert.equal(resettable.some((s) => s.id === 'advanced.cost'), false);
});

test('getResettableSettings excludes a locked row', async () => {
    const reg = await loadRegistry();
    const floor = reg.getSetting('behaviour.floor.secrets');
    assert.equal(floor.kind, 'locked');
    const resettable = reg.getResettableSettings('behaviour');
    assert.equal(resettable.some((s) => s.id === 'behaviour.floor.secrets'), false);
});

test('getResettableSettings excludes a row with no defaultValue', async () => {
    const reg = await loadRegistry();
    const shortcuts = reg.getSetting('appearance.keyboard-shortcuts');
    assert.equal(Object.prototype.hasOwnProperty.call(shortcuts, 'defaultValue')
        && shortcuts.defaultValue !== undefined && shortcuts.defaultValue !== null, false);
    const resettable = reg.getResettableSettings('shortcuts');  // S7: its own section
    assert.equal(resettable.some((s) => s.id === 'appearance.keyboard-shortcuts'), false);
});

test('deriveTimeoutSettings emits one descriptor per server row', async () => {
    const reg = await loadRegistry();
    const rows = [
        { key: 'repl', label: 'Python code runs', help_text: 'How long Python may run.' },
        { key: 'bash', label: 'Bash commands', help_text: 'How long bash may run.' }
    ];
    const derived = reg.deriveTimeoutSettings(rows);
    assert.equal(derived.length, 2);
    assert.equal(derived[0].id, 'advanced.timeout.repl');
    assert.equal(derived[0].section, 'advanced');
    assert.equal(derived[1].id, 'advanced.timeout.bash');
    const ids = reg.getAllSettingIds({ timeoutRows: rows });
    assert.ok(ids.includes('advanced.timeout.repl'));
    assert.ok(ids.includes('advanced.timeout.bash'));
});

test('deriveReviewSettings emits one descriptor per review group', async () => {
    const reg = await loadRegistry();
    const groups = [
        { group_id: 'shell', label: 'Runs commands or code' },
        { group_id: 'net', label: 'Talks to the network' }
    ];
    const derived = reg.deriveReviewSettings(groups);
    assert.equal(derived.length, 2);
    assert.equal(derived[0].id, 'behaviour.review.shell');
    assert.equal(derived[0].section, 'behaviour');
    const ids = reg.getAllSettingIds({ reviewGroups: groups });
    assert.ok(ids.includes('behaviour.review.shell'));
    assert.ok(ids.includes('behaviour.review.net'));
});

test('the one secret-kind row is the RAG key (the Telegram bot token is retired)', async () => {
    const reg = await loadRegistry();
    const secrets = reg.SETTINGS_REGISTRY.filter((s) => s.control && s.control.type === 'secret');
    const ids = secrets.map((s) => s.id).sort();
    assert.deepEqual(ids, [
        'advanced.rag-api-key'
    ]);
    const apiKeys = reg.getSetting('model-providers.api-keys');
    assert.equal(apiKeys.kind, 'surface',
        'shared API keys stay a surface; inner cards are not harvested rows');
});

test('every surface has a render function', async () => {
    const reg = await loadRegistry();
    const surfaces = reg.SETTINGS_REGISTRY.filter((s) => s.kind === 'surface');
    assert.ok(surfaces.length >= 8, 'too few surfaces; census was truncated');
    for (const s of surfaces) {
        assert.equal(typeof s.render, 'function',
            'surface ' + s.id + ' has no render function');
    }
});

test('locked rows have no switch control', async () => {
    const reg = await loadRegistry();
    const locked = reg.SETTINGS_REGISTRY.filter((s) => s.kind === 'locked');
    assert.ok(locked.length >= 7, 'assist + floor locked rows missing');
    for (const s of locked) {
        assert.equal(s.control.type, 'locked');
    }
});
