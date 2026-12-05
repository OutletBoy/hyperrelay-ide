// tests/test_keyplan_ui.js -- modeldefaults-c2 (R3), page list marks & cache drop EXECUTED.
//
// Runs the real modules (model-pick-source.js, roster-model-list.js,
// chat-model-plan-mark.js, rebuild_stream_client.js) under the settings dom shim.
// Executed by tests/test_keyplan.py via `node --test`.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom, makeEl } = require('./settings_redesign/dom-shim');

const ROOT = path.join(__dirname, '..');
const MPS = path.join(ROOT, 'js', 'services', 'model-pick-source.js');
const RML = path.join(ROOT, 'js', 'components', 'settings', 'roster-model-list.js');
const PLAN_MARK = path.join(ROOT, 'js', 'components', 'chat-model-plan-mark.js');
const STREAM_CLIENT = path.join(ROOT, 'js', 'services', 'rebuild_stream_client.js');

function loadModelPickSource(fetchImpl) {
    installDom();
    global.fetch = fetchImpl;
    delete global.window.ModelPickSource;
    const src = fs.readFileSync(MPS, 'utf8');
    new Function('window', 'document', 'fetch', 'console', src)(
        global.window, global.document, fetchImpl, console
    );
    return global.window.ModelPickSource;
}

async function loadRosterModelList(fetchImpl) {
    installDom();
    global.fetch = fetchImpl;
    return import(pathToFileURL(RML).href + '?t=' + Date.now() + Math.random());
}

function loadPlanMark() {
    installDom();
    delete global.window.ChatModelPlanMark;
    const listeners = {};
    global.document.addEventListener = function (type, fn) {
        (listeners[type] = listeners[type] || []).push(fn);
    };
    global.document.dispatchEvent = function (ev) {
        (listeners[ev.type] || []).forEach((fn) => fn(ev));
        return true;
    };
    global.CustomEvent = function CustomEvent(type, init) {
        this.type = type;
        this.detail = init && init.detail ? init.detail : null;
    };
    const src = fs.readFileSync(PLAN_MARK, 'utf8');
    new Function('window', 'document', 'CustomEvent', 'console', src)(
        global.window, global.document, global.CustomEvent, console
    );
    return { listeners, api: global.window.ChatModelPlanMark };
}

test('test_kp_list_mark_words: chat and Settings lists draw Not on this keys plan optgroup with selectable rows', async () => {
    // Chat list (ModelPickSource)
    const mps = loadModelPickSource(async () => ({
        ok: true,
        json: async () => ({
            models: [
                { model_id: 'gemini-4-hydrogen', display_name: 'Gemini 4 Hydrogen' },
                {
                    model_id: 'gemini-4-argon',
                    display_name: 'Gemini 4 Argon',
                    not_on_plan: true,
                    not_on_plan_reason: "This model is not offered on Google's free tier.",
                },
            ],
            absent_model_ids: [],
        }),
    }));
    const resolved = await mps.resolveModels({
        id: 'seat-g', provider: 'google', model: 'gemini-4-hydrogen',
    });
    const sel = makeEl('select');
    mps.appendModelOptions(sel, resolved.models);

    const groups = sel.children.filter((c) => c.tagName === 'OPTGROUP');
    const blockedGrp = groups.find((g) => g.label === "Not on this key's plan");
    assert.ok(blockedGrp, 'chat list must render optgroup "Not on this key\'s plan"');
    assert.equal(blockedGrp.children.length, 1);
    const blockedOpt = blockedGrp.children[0];
    assert.equal(blockedOpt.value, 'gemini-4-argon');
    assert.ok(blockedOpt.textContent.includes("Not on this key's plan"));
    assert.ok(!blockedOpt.disabled, 'chat option must remain selectable');
    assert.equal(blockedOpt.getAttribute('data-not-on-plan'), '1');

    // Settings list (roster-model-list.js)
    const rml = await loadRosterModelList(async (url) => {
        if (String(url).includes('known-models')) {
            return { ok: true, json: async () => ({ models: [] }) };
        }
        return {
            ok: true,
            json: async () => ({
                live: true,
                sources: [{ label: 'from AI Studio', ok: true, count: 2 }],
                models: [
                    { model_id: 'gemini-4-hydrogen', display_name: 'Gemini 4 Hydrogen', sources: ['from AI Studio'] },
                    {
                        model_id: 'gemini-4-argon',
                        display_name: 'Gemini 4 Argon',
                        sources: ['from AI Studio'],
                        not_on_plan: true,
                        not_on_plan_reason: "Not on this key's plan",
                    },
                ],
            }),
        };
    });
    const host = makeEl('div');
    const settingsSel = makeEl('select');
    host.appendChild(settingsSel);
    await rml.populateModelDropdown(settingsSel, 'google');
    const sGroups = settingsSel.children.filter((c) => c.tagName === 'OPTGROUP');
    const sBlocked = sGroups.find((g) => g.label === "Not on this key's plan");
    assert.ok(sBlocked, 'Settings list must render optgroup "Not on this key\'s plan"');
    assert.equal(sBlocked.children.length, 1);
    assert.equal(sBlocked.children[0].value, 'gemini-4-argon');
    assert.ok(sBlocked.children[0].textContent.includes("Not on this key's plan"));
});

test('test_kp_page_torn_row_unmarked: torn or non-boolean not_on_plan rows draw unmarked without crashing', async () => {
    const mps = loadModelPickSource(async () => ({
        ok: true,
        json: async () => ({
            models: [
                null,
                { model_id: 'gemini-4-hydrogen', display_name: 'Gemini 4 Hydrogen', not_on_plan: 'yes' },
                { model_id: 'gemini-4-neon', display_name: 'Gemini 4 Neon', not_on_plan: 1, not_on_plan_reason: 42 },
                { model_id: '', display_name: 'Broken' },
            ],
            absent_model_ids: [],
        }),
    }));
    const resolved = await mps.resolveModels({
        id: 'seat-g', provider: 'google', model: 'gemini-4-hydrogen',
    });
    const sel = makeEl('select');
    mps.appendModelOptions(sel, resolved.models);
    const groups = sel.children.filter((c) => c.tagName === 'OPTGROUP');
    assert.equal(groups.find((g) => g.label === "Not on this key's plan"), undefined);
    const allOpts = groups.flatMap((g) => g.children);
    assert.ok(allOpts.some((o) => o.value === 'gemini-4-hydrogen'));
    assert.ok(allOpts.some((o) => o.value === 'gemini-4-neon'));
});

test('test_kp_every_model_marked_shown: when every model is marked, all are still shown in the group', async () => {
    const mps = loadModelPickSource(async () => ({
        ok: true,
        json: async () => ({
            models: [
                { model_id: 'gemini-4-argon', display_name: 'Gemini 4 Argon', not_on_plan: true },
                { model_id: 'gemini-4-neon', display_name: 'Gemini 4 Neon', not_on_plan: true },
            ],
            absent_model_ids: [],
        }),
    }));
    const resolved = await mps.resolveModels({
        id: 'seat-g', provider: 'google', model: 'gemini-4-argon',
    });
    const sel = makeEl('select');
    mps.appendModelOptions(sel, resolved.models);
    const groups = sel.children.filter((c) => c.tagName === 'OPTGROUP');
    const blockedGrp = groups.find((g) => g.label === "Not on this key's plan");
    assert.ok(blockedGrp, 'all-marked list must still render the optgroup');
    assert.deepEqual(
        blockedGrp.children.map((o) => o.value),
        ['gemini-4-argon', 'gemini-4-neon'],
    );
});

test('test_kp_chat_cache_dropped: hr:turnError model_not_on_plan clears chat model list cache for that seat', () => {
    loadPlanMark();
    const cleared = [];
    global.window.clearChatModelListCache = (id) => cleared.push(id);
    global.window.activeAgentId = 'seat-argon';

    // Unrelated error code does NOT drop the cache.
    global.document.dispatchEvent(new global.CustomEvent('hr:turnError', {
        detail: { code: 'rate_limited', message: 'busy', agent_id: 'seat-argon' },
    }));
    assert.deepEqual(cleared, []);

    // model_not_on_plan drops the cache for the seat.
    global.document.dispatchEvent(new global.CustomEvent('hr:turnError', {
        detail: { code: 'model_not_on_plan', message: 'not on plan', agent_id: 'seat-argon' },
    }));
    assert.deepEqual(cleared, ['seat-argon']);

    // Verify rebuild_stream_client.js dispatches hr:turnError on turn_error frames.
    const clientSrc = fs.readFileSync(STREAM_CLIENT, 'utf8');
    assert.ok(clientSrc.includes("new CustomEvent('hr:turnError'"),
        'rebuild_stream_client.js must dispatch hr:turnError on turn_error');
});
