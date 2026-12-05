/*
 * keypool-b2b -- the step-by-step provider guide on Settings > Model &
 * providers > API keys: its data and pill rules (provider-guide-data.js), its
 * pictures (provider-guide-pictures.js) and the frame (provider-guide.js),
 * painted into the settings DOM shim (dom-shim.js; createElementNS is added
 * here, the shim has none). The browser half -- real clicks, keys and taps at
 * 1280 and 390 against the real server -- is test_provider_guide.py.
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-30-keypool-b2b-the-provider-guide.md
 * Run: node --test tests/settings_redesign/test_provider_guide.js
 *      (test_provider_guide.py runs it from pytest)
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom, makeEl } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const STORE_KEY = 'hr-provider-guides-open';

function url(rel) {
    return pathToFileURL(path.join(ROOT, ...rel.split('/'))).href;
}

/* A fresh copy of the frame (its memory starts empty) over a fresh DOM. */
async function fresh(opts) {
    opts = opts || {};
    global.window = {};
    const dom = installDom();
    dom.document.createElementNS = function (_ns, tag) { return makeEl(tag); };
    if (opts.storage === 'blocked') {
        Object.defineProperty(global.window, 'localStorage', {
            get() { throw new Error('SecurityError: storage is blocked'); }, configurable: true
        });
    } else if (opts.storage === 'refuses') {
        global.window.localStorage = { getItem() { return null; }, setItem() { throw new Error('QuotaExceededError'); } };
    } else if (opts.saved !== undefined) {
        global.window.localStorage.setItem(STORE_KEY, opts.saved);
    }
    const bust = '?t=' + Date.now() + Math.random();
    const guide = await import(url('js/components/settings/provider-guide.js') + bust);
    return { dom, guide };
}

async function data() {
    return import(url('js/components/settings/provider-guide-data.js'));
}

function q(root, sel) { return root.querySelector(sel); }

function row(section, id) { return q(section, '[data-guide-provider="' + id + '"]'); }
function toggle(section, id) { return q(row(section, id), '[data-guide-toggle]'); }
function panel(section, id) { return q(row(section, id), '[data-guide-panel]'); }
function pills(section, id, tab) {
    const p = q(row(section, id), '[data-guide-tabpanel="' + id + ':' + (tab || 'setup') + '"]');
    return p.querySelectorAll('[data-guide-step]').map((li) => {
        const pill = q(li, '[data-guide-pill]');
        return pill ? pill.getAttribute('data-pill') : '';
    });
}

function key(provider, ok) {
    return { id: 'k_' + provider + (ok === undefined ? '' : ok), provider: provider,
        last_check: ok === undefined ? null : { ok: ok, kind: ok ? 'ok' : 'invalid' } };
}

function pool(provider, members) {
    return { id: 'pool_' + provider, provider: provider, members: members };
}

const EMPTY = { keys: [], pools: [] };

function paint(guide, list, opts) {
    const wrap = document.createElement('div');
    document.body.appendChild(wrap);
    const section = guide.paintProviderGuides(wrap, list || EMPTY, Object.assign({ schedule() {} }, opts || {}));
    return { wrap, section };
}

function press(node, name) {
    node.dispatchEvent({ type: 'keydown', key: name, target: node, preventDefault() {}, stopPropagation() {} });
}

// ================================================================ the data

test('every provider guide has its steps, safe links and drawn pictures', async () => {
    const d = await data();
    const pics = await import(url('js/components/settings/provider-guide-pictures.js'));
    assert.deepEqual(Object.keys(d.GUIDES).sort(), ['anthropic', 'deepseek', 'google', 'openai', 'vertex', 'xai']);
    Object.values(d.GUIDES).forEach((g) => {
        assert.ok(g.label && g.blurb, g.id);
        assert.ok(g.docs && /^https:\/\//.test(g.docs.href), g.id + ' links its own docs page');
        assert.ok(g.tabs.length >= 1 && g.tabs[0].id === 'setup', g.id);
        g.tabs.forEach((tab) => {
            const ids = tab.steps.map((s) => s.id);
            assert.equal(new Set(ids).size, ids.length, g.id + ' step ids are unique');
            tab.steps.forEach((s) => {
                assert.ok(s.title && s.help, g.id + ':' + s.id);
                if (s.link) assert.ok(/^https:\/\//.test(s.link.href), g.id + ':' + s.id + ' link');
                if (s.picture) assert.ok(pics.PICTURES.indexOf(s.picture) !== -1, s.picture + ' is drawn');
            });
        });
    });
});

test('a provider with no entry gets the plain three-step frame, with or without its key page', async () => {
    const d = await data();
    const g = d.guideFor('newco', 'NewCo', 'https://newco.example/keys');
    assert.equal(g.plain, true);
    assert.deepEqual(g.tabs[0].steps.map((s) => s.id), ['make-key', 'paste', 'check']);
    assert.equal(g.tabs[0].steps[0].link.href, 'https://newco.example/keys');
    assert.equal(d.guideFor('newco', 'NewCo').tabs[0].steps[0].link, null);
    assert.equal(d.guideFor('google').plain, undefined, 'a filled guide is never the plain frame');
});

test('the pills read only what the page loaded: nothing saved', async () => {
    const d = await data();
    const g = d.deriveGuide(d.GUIDES.google, EMPTY);
    assert.equal(g.ready, false);
    assert.deepEqual(g.tabs[0].steps, ['not-yet', 'not-yet', 'not-yet', 'optional']);
    const v = d.deriveGuide(d.GUIDES.vertex, EMPTY);
    assert.deepEqual(v.tabs[0].steps, ['unknown', 'not-yet', 'not-yet', 'not-yet']);
    assert.deepEqual(v.tabs[1].steps, ['', '', '', ''], 'the free trial is Google\'s: no pill claims it');
});

test('a saved key turns its steps green; only a passed check turns "works" green', async () => {
    const d = await data();
    assert.deepEqual(d.deriveGuide(d.GUIDES.google, { keys: [key('google')] }).tabs[0].steps,
        ['done', 'done', 'not-yet', 'optional']);
    assert.deepEqual(d.deriveGuide(d.GUIDES.google, { keys: [key('google', false)] }).tabs[0].steps,
        ['done', 'done', 'not-yet', 'optional'], 'a refused key is saved, not working');
    const ok = d.deriveGuide(d.GUIDES.google, { keys: [key('google', true)] });
    assert.equal(ok.ready, true);
    assert.deepEqual(ok.tabs[0].steps, ['done', 'done', 'done', 'optional']);
});

test('negative: another provider\'s key turns nothing green', async () => {
    const d = await data();
    const g = d.deriveGuide(d.GUIDES.google, { keys: [key('anthropic', true)], pools: [pool('vertex', [{ last_check: { kind: 'ok' } }, {}])] });
    assert.deepEqual(g.tabs[0].steps, ['not-yet', 'not-yet', 'not-yet', 'optional']);
});

test('a pool key counts: saved, works (its own check), and two keys make the pool step', async () => {
    const d = await data();
    const one = d.deriveGuide(d.GUIDES.google, { pools: [pool('google', [{ last_check: null }])] });
    assert.deepEqual(one.tabs[0].steps, ['done', 'done', 'not-yet', 'add-second'],
        'a pool of one key is made, and the step says to add a second (fix round, CQ 5)');
    assert.equal(d.PILL_TEXT['add-second'], 'Add a second key');
    const two = d.deriveGuide(d.GUIDES.google, { pools: [pool('google', [{ last_check: { kind: 'ok' } }, {}])] });
    assert.deepEqual(two.tabs[0].steps, ['done', 'done', 'done', 'done']);
    const bad = d.deriveGuide(d.GUIDES.google, { pools: [pool('google', [{ last_check: { kind: 'refused' } }])] });
    assert.equal(bad.ready, false, 'a pool key whose check failed does not work');
});

test('the Google Cloud project: on a pool key it is done; a single key keeps it on its model', async () => {
    const d = await data();
    const single = d.deriveGuide(d.GUIDES.vertex, { keys: [key('vertex')] });
    assert.deepEqual(single.tabs[0].steps, ['unknown', 'done', 'on-model', 'not-yet']);
    const pooled = d.deriveGuide(d.GUIDES.vertex, { pools: [pool('vertex', [{ vertex_project: 'p-1' }])] });
    assert.equal(pooled.tabs[0].steps[2], 'done');
    const noProject = d.deriveGuide(d.GUIDES.vertex, { pools: [pool('vertex', [{ vertex_project: '' }])] });
    assert.equal(noProject.tabs[0].steps[2], 'not-yet', 'negative: a pool key with no project');
    const works = d.deriveGuide(d.GUIDES.vertex, { keys: [key('vertex', true)] });
    assert.equal(works.tabs[0].steps[0], 'done', 'a working key proves the account and its billing');
});

test('a refusal names what failed, and the guide finds the step that fixes it', async () => {
    const d = await data();
    assert.equal(d.failureOf('vertex_project', 400), 'project');
    assert.equal(d.failureOf('api_key', 400), 'key');
    assert.equal(d.failureOf('api_key', 409), '', 'negative: a key already saved is no setup failure');
    assert.equal(d.failureOf('name', 400), '', 'negative: a name the person typed');
    assert.deepEqual(d.stepForFailure(d.GUIDES.vertex, 'project'), { tab: 'setup', step: 'paste', index: 2 });
    assert.deepEqual(d.stepForFailure(d.GUIDES.google, 'key'), { tab: 'setup', step: 'make-key', index: 0 });
    assert.deepEqual(d.stepForFailure(d.GUIDES.xai, 'credit'), { tab: 'setup', step: 'account', index: 0 });
    assert.deepEqual(d.stepForFailure(d.GUIDES.google, 'nothing-fixes-this'), { tab: 'setup', step: 'make-key', index: 0 });
});

test('the free trial states Google\'s terms as read, no other figure, and links Google\'s page', async () => {
    const d = await data();
    const trial = d.GUIDES.vertex.tabs[1];
    assert.equal(trial.id, 'trial');
    assert.equal(trial.label, 'Get the free trial');
    const words = [trial.intro].concat(trial.steps.map((s) => s.title + ' ' + s.help)).join(' ');
    ['$300', '90 days', '$0 to $1', 'not a charge', 'Google Maps Platform', 'Firebase', 'never had the free trial',
        'does not turn into a paid account by itself', 'deleted 30 days later', 'cannot pay for Gemini API costs in Google AI Studio',
        'Google\'s offer', 'may change'].forEach((w) => assert.ok(words.indexOf(w) !== -1, w));
    assert.deepEqual([...new Set(words.match(/\$\d+/g))].sort(), ['$0', '$1', '$300']);
    assert.equal(trial.footer.href, 'https://docs.cloud.google.com/free/docs/free-cloud-features');
    assert.ok(d.FREE_TIER_NOTE.indexOf('improve its products') !== -1);
    assert.ok(d.GUIDES.google.tabs[0].steps[3].note === d.FREE_TIER_NOTE, 'the free-tier line sits beside the pool step');
    assert.ok(d.PROJECT_NOTE.indexOf('keeps the project box it had') !== -1, 'the b2a carry: _share_pool keeps it');
});

test('every picture is our own drawn SVG with words for a screen reader', async () => {
    await fresh();
    const pics = await import(url('js/components/settings/provider-guide-pictures.js') + '?t=' + Math.random());
    assert.ok(pics.PICTURES.length >= 4);
    pics.PICTURES.forEach((name) => {
        const svg = pics.picture(name);
        assert.equal(svg.tagName, 'SVG', name);
        assert.equal(svg.getAttribute('role'), 'img', name);
        assert.ok((svg.getAttribute('aria-label') || '').length > 20, name + ' says what it shows');
        assert.ok(svg.getAttribute('viewBox'), name);
    });
    assert.equal(pics.picture('no-such-picture'), null);
});

// ================================================================ the frame

test('one row per provider on the page, each guide closed by default', async () => {
    const { guide } = await fresh();
    const { section } = paint(guide);
    const ids = section.querySelectorAll('[data-guide-provider]').map((r) => r.getAttribute('data-guide-provider'));
    assert.deepEqual(ids, ['anthropic', 'openai', 'google', 'xai', 'deepseek', 'vertex']);
    ids.forEach((id) => {
        const t = toggle(section, id);
        assert.equal(t.tagName, 'BUTTON');
        assert.equal(t.getAttribute('aria-expanded'), 'false');
        assert.equal(t.getAttribute('aria-controls'), panel(section, id).getAttribute('id'));
        assert.equal(panel(section, id).hidden, true);
        assert.ok(t.textContent.indexOf('How to set this up') !== -1);
    });
});

test('the link opens the guide in place, and the choice is remembered', async () => {
    const { guide } = await fresh();
    const { section } = paint(guide);
    toggle(section, 'google').click();
    assert.equal(toggle(section, 'google').getAttribute('aria-expanded'), 'true');
    assert.equal(panel(section, 'google').hidden, false);
    assert.deepEqual(JSON.parse(window.localStorage.getItem(STORE_KEY)), ['google']);
    toggle(section, 'google').click();
    assert.equal(panel(section, 'google').hidden, true);
    assert.deepEqual(JSON.parse(window.localStorage.getItem(STORE_KEY)), [], 'remembered closed');
});

test('a guide left open opens again on the next visit; a closed one stays closed', async () => {
    const { guide } = await fresh({ saved: '["vertex"]' });
    const { section } = paint(guide);
    assert.equal(panel(section, 'vertex').hidden, false);
    assert.equal(panel(section, 'google').hidden, true);
});

test('a broken memory is ignored, never a crash', async () => {
    const { guide } = await fresh({ saved: '{not json' });
    const { section } = paint(guide);
    assert.equal(panel(section, 'google').hidden, true);
});

test('storage blocked: the guide still opens; the choice just is not kept', async () => {
    for (const mode of ['blocked', 'refuses']) {
        const { guide } = await fresh({ storage: mode });
        const { section } = paint(guide);
        toggle(section, 'google').click();
        assert.equal(panel(section, 'google').hidden, false, mode);
        toggle(section, 'google').click();
        assert.equal(panel(section, 'google').hidden, true, mode);
    }
});

test('the free-trial tab never shows until opened; arrows, Home and End move between tabs', async () => {
    const { guide } = await fresh();
    const { section } = paint(guide);
    toggle(section, 'vertex').click();
    const r = row(section, 'vertex');
    const setupTab = q(r, '[data-guide-tab="vertex:setup"]');
    const trialTab = q(r, '[data-guide-tab="vertex:trial"]');
    const trialPanel = q(r, '[data-guide-tabpanel="vertex:trial"]');
    assert.equal(q(r, '[role="tablist"]').getAttribute('aria-label'), 'Google Vertex AI setup guide');
    assert.equal(setupTab.getAttribute('aria-selected'), 'true');
    assert.equal(trialTab.getAttribute('aria-selected'), 'false');
    assert.equal(trialTab.getAttribute('tabindex'), '-1');
    assert.equal(trialPanel.hidden, true);
    press(setupTab, 'ArrowRight');
    assert.equal(trialTab.getAttribute('aria-selected'), 'true');
    assert.equal(document.activeElement, trialTab);
    assert.equal(trialPanel.hidden, false);
    assert.equal(q(r, '[data-guide-tabpanel="vertex:setup"]').hidden, true);
    press(trialTab, 'Home');
    assert.equal(setupTab.getAttribute('aria-selected'), 'true');
    press(setupTab, 'End');
    assert.equal(trialTab.getAttribute('aria-selected'), 'true');
    press(trialTab, 'ArrowRight');
    assert.equal(setupTab.getAttribute('aria-selected'), 'true', 'the arrows wrap');
    trialTab.click();
    assert.equal(trialPanel.hidden, false);
    toggle(section, 'vertex').click();
    toggle(section, 'vertex').click();
    assert.equal(trialPanel.hidden, true, 'opened again, the guide starts on Set up');
    assert.equal(setupTab.getAttribute('aria-selected'), 'true');
});

test('a guide with one tab draws no tab list', async () => {
    const { guide } = await fresh();
    const { section } = paint(guide);
    assert.equal(q(row(section, 'google'), '[role="tablist"]'), null);
});

test('Hide these steps closes the guide and puts focus back on its link', async () => {
    const { guide } = await fresh();
    const { section } = paint(guide);
    toggle(section, 'openai').click();
    q(row(section, 'openai'), '[data-guide-close]').click();
    assert.equal(panel(section, 'openai').hidden, true);
    assert.equal(document.activeElement, toggle(section, 'openai'));
    assert.deepEqual(JSON.parse(window.localStorage.getItem(STORE_KEY)), []);
});

test('the pills come from the list, and a repaint with a newer list turns them green while open', async () => {
    const { guide } = await fresh();
    let { wrap, section } = paint(guide);
    toggle(section, 'anthropic').click();
    assert.deepEqual(pills(section, 'anthropic'), ['not-yet', 'not-yet', 'not-yet']);
    // the list re-read (another tab saved a key): the surface paints a new wrap
    wrap.parentNode.removeChild(wrap);
    ({ section } = paint(guide, { keys: [key('anthropic', true)], pools: [] }));
    assert.equal(panel(section, 'anthropic').hidden, false, 'still open after the re-read');
    assert.deepEqual(pills(section, 'anthropic'), ['done', 'done', 'done']);
    assert.ok(q(row(section, 'anthropic'), '[data-guide-ready]'), 'the row says it is set up');
    assert.equal(q(row(section, 'google'), '[data-guide-ready]'), null);
});

test('a pill says its state in words, not by colour alone', async () => {
    const { guide } = await fresh();
    const { section } = paint(guide, { keys: [key('google')], pools: [] });
    toggle(section, 'google').click();
    const texts = q(row(section, 'google'), '[data-guide-tabpanel="google:setup"]').querySelectorAll('[data-guide-pill]')
        .map((p) => p.textContent.trim());
    assert.deepEqual(texts, ['Done', 'Done', 'Not yet', 'Optional']);
});

test('a failed step opens its guide at the step that fixes it, even when remembered closed', async () => {
    const { guide } = await fresh({ saved: '[]' });
    paint(guide);
    assert.equal(guide.openGuideAt('vertex', 'project'), true);
    const section = document.querySelector('[data-provider-guides]');
    assert.equal(panel(section, 'vertex').hidden, false);
    const target = section.querySelectorAll('[data-guide-target]');
    assert.equal(target.length, 1);
    assert.equal(target[0].getAttribute('data-guide-step'), 'paste');
    assert.equal(q(row(section, 'vertex'), '[data-guide-tab="vertex:setup"]').getAttribute('aria-selected'), 'true');
    assert.equal(window.localStorage.getItem(STORE_KEY), '[]', 'opened for the person, not chosen: nothing kept');
    assert.ok(q(target[0], '[data-guide-target-note]'), 'the step says it fixes what failed');
});

test('opening at a step survives the list re-read; closing the guide clears the mark', async () => {
    const { guide } = await fresh();
    let { wrap } = paint(guide);
    guide.openGuideAt('google', 'key');
    wrap.parentNode.removeChild(wrap);
    let { section } = paint(guide, { keys: [key('google', false)], pools: [] });
    assert.equal(panel(section, 'google').hidden, false);
    assert.equal(section.querySelectorAll('[data-guide-target]').length, 1);
    toggle(section, 'google').click();
    section = document.querySelector('[data-provider-guides]');   // drawn again without the mark
    assert.equal(panel(section, 'google').hidden, true);
    toggle(section, 'google').click();
    assert.equal(section.querySelectorAll('[data-guide-target]').length, 0);
});

test('a check that says the key does not work names the step to open; any other answer names none', async () => {
    const d = await data();
    assert.equal(d.failureOfCheck({ ok: false, kind: 'invalid' }), 'key');
    assert.equal(d.failureOfCheck({ ok: false, kind: 'credits' }), 'credit');
    assert.equal(d.failureOfCheck({ ok: true, kind: 'ok' }), '');
    assert.equal(d.failureOfCheck({ ok: false, kind: 'needs_address' }), '', 'needs a model: no setup step fixes it');
    assert.equal(d.failureOfCheck({ ok: false, kind: 'unreachable' }), '', 'a kind no step fixes');
    assert.equal(d.failureOfCheck(null), '', 'the check did not finish');
});

test('opening at a step is said aloud after the words that caused it; a quiet opening says nothing', async () => {
    const { guide } = await fresh();
    paint(guide);
    guide.openGuideAt('google', 'credit', { lead: 'This key does not work.' });
    const live = document.getElementById('set-live-page');
    assert.ok(live, 'the page live region');
    assert.equal(live.textContent,
        'This key does not work. The Google AI Studio guide is open at step 3: Check that it works.');
    live.textContent = '';
    guide.openGuideAt('vertex', 'project', { quiet: true });
    assert.equal(live.textContent, '', 'a dialog says its own words; the guide behind it stays quiet');
    assert.equal(panel(document.querySelector('[data-provider-guides]'), 'vertex').hidden, false, 'but it opens');
});

test('negative: a provider the page does not list opens nothing', async () => {
    const { guide } = await fresh();
    paint(guide);
    assert.equal(guide.openGuideAt('azure_openai', 'key'), false);
    assert.equal(guide.openGuideAt('', 'key'), false);
    assert.equal(document.querySelectorAll('[data-guide-target]').length, 0);
});

test('a provider added later with no guide gets the plain frame, never a crash', async () => {
    const { guide } = await fresh();
    const providers = [{ id: 'newco', label: 'NewCo', where: 'https://newco.example/keys' }];
    const { section } = paint(guide, EMPTY, { providers });
    toggle(section, 'newco').click();
    assert.deepEqual(pills(section, 'newco'), ['not-yet', 'not-yet', 'not-yet']);
    assert.ok(q(row(section, 'newco'), '[data-guide-plain]'), 'it says there is no detailed guide yet');
    assert.equal(guide.openGuideAt('newco', 'key'), true);
});

test('while a guide is open the list is re-read on a timer; with every guide closed nothing runs', async () => {
    const { guide } = await fresh();
    const timers = [];
    let reloads = 0;
    const opts = { schedule(fn, ms) { timers.push({ fn, ms }); }, reload() { reloads += 1; } };
    const { section } = paint(guide, EMPTY, opts);
    assert.equal(timers.length, 0, 'nothing open: no timer');
    toggle(section, 'google').click();
    assert.equal(timers.length, 1);
    assert.equal(timers[0].ms, guide.WATCH_MS);
    timers.shift().fn();
    assert.equal(reloads, 1);
    assert.equal(timers.length, 1, 'and again while it stays open');
    toggle(section, 'google').click();
    timers.shift().fn();
    assert.equal(reloads, 1, 'closed: no re-read');
    assert.equal(timers.length, 0, 'and the timer stops');
});

test('a hidden page is not re-read; the timer waits for it', async () => {
    const { guide } = await fresh({ saved: '["google"]' });
    const timers = [];
    let reloads = 0;
    paint(guide, EMPTY, { schedule(fn) { timers.push(fn); }, reload() { reloads += 1; } });
    document.hidden = true;
    timers.shift()();
    assert.equal(reloads, 0);
    assert.equal(timers.length, 1);
    document.hidden = false;
    timers.shift()();
    assert.equal(reloads, 1);
});

test('keyboard focus inside a guide comes back to the same control after a repaint', async () => {
    const { guide } = await fresh();
    let { wrap, section } = paint(guide);
    toggle(section, 'vertex').click();
    q(row(section, 'vertex'), '[data-guide-tab="vertex:trial"]').focus();
    const spot = guide.guideFocusSpot(document.activeElement);
    assert.deepEqual(spot, { attr: 'data-guide-tab', value: 'vertex:trial' });
    wrap.parentNode.removeChild(wrap);
    ({ wrap, section } = paint(guide));
    guide.restoreGuideFocus(wrap, spot);
    assert.equal(document.activeElement.getAttribute('data-guide-tab'), 'vertex:trial');
    assert.equal(guide.guideFocusSpot(document.createElement('button')), null, 'negative: focus elsewhere');
});

test('every outside link opens in a new tab without handing the page over', async () => {
    const { guide } = await fresh({ saved: '["google","vertex"]' });
    const { section } = paint(guide);
    const links = section.querySelectorAll('a');
    assert.ok(links.length >= 6);
    links.forEach((a) => {
        assert.ok(/^https:\/\//.test(a.getAttribute('href')), a.getAttribute('href'));
        assert.equal(a.getAttribute('target'), '_blank');
        assert.equal(a.getAttribute('rel'), 'noopener noreferrer');
    });
});

// ======================================================= the hooks that open it

/* Check key on a key's row with a faked server answer: what the row hands to
 * actions.failed, and what it says itself. */
async function checkRow(body, failed, during) {
    await fresh();
    const rowMod = await import(url('js/components/settings/api-keys-row.js') + '?t=' + Date.now() + Math.random());
    global.fetch = async () => ({ status: 200, json: async () => body });
    const calls = [];
    const key = { id: 'k_1', name: 'Work', provider: 'google', preview: 'AIza...7f2a', last_check: null };
    const actions = { checked() {}, gone() {} };
    if (failed !== undefined) actions.failed = (k, check, words) => { calls.push({ k, check, words }); return failed; };
    const node = rowMod.paintKeyRow(key, actions);
    document.body.appendChild(node);
    q(node, '[data-key-check]').focus();
    q(node, '[data-key-check]').click();
    if (during) during(node);
    for (let i = 0; i < 6; i += 1) await new Promise((r) => setImmediate(r));
    delete global.fetch;
    const live = document.getElementById('set-live-page');
    return { calls, said: live ? live.textContent : '', node };
}

test('a check that fails hands the answer to the guide, which says it in one message', async () => {
    const { calls, said } = await checkRow({ ok: false, kind: 'invalid', reason: 'Google turned this key down.' }, true);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].k.id, 'k_1');
    assert.equal(calls[0].check.kind, 'invalid');
    assert.equal(calls[0].words, 'Google turned this key down.');
    assert.equal(said, '', 'the guide said it (here: a spy that says nothing); the row stays quiet');
});

test('negative: a failure no guide opens for is still said by the row', async () => {
    const { calls, said } = await checkRow({ ok: false, kind: 'invalid', reason: 'Google turned this key down.' }, false);
    assert.equal(calls.length, 1);
    assert.equal(said, 'Google turned this key down.');
});

test('negative: a key that works opens no guide', async () => {
    const { calls, said } = await checkRow({ ok: true, kind: 'ok', reason: 'This key works with Google AI Studio.' }, true);
    assert.equal(calls.length, 0);
    assert.equal(said, 'This key works with Google AI Studio.');
});

test('a row with no guide hook says its own words (the hook is optional)', async () => {
    const { said } = await checkRow({ ok: false, kind: 'invalid', reason: 'Google turned this key down.' });
    assert.equal(said, 'Google turned this key down.');
});

test('a refused first key of a new pool names its guide: the project is Vertex, else the shape, else none', async () => {
    const d = await data();
    assert.equal(d.newPoolGuide('vertex_project', 'google'), 'vertex', 'the project box is Google Vertex AI\'s');
    assert.equal(d.newPoolGuide('vertex_project', ''), 'vertex');
    assert.equal(d.newPoolGuide('api_key', 'anthropic'), 'anthropic');
    assert.equal(d.newPoolGuide('api_key', 'google'), 'google', 'an AIza key: Google AI Studio first');
    assert.equal(d.newPoolGuide('api_key', ''), '', 'negative: a key of no known shape opens no guide (never a wrong one)');
});

test('a refusal opens a guide only for the failures a step fixes', async () => {
    const d = await data();
    assert.equal(d.failureOf('api_key', 400), 'key');
    assert.equal(d.failureOf('api_key', 409), '', 'a key already saved: no step fixes it');
    assert.equal(d.failureOf('vertex_project', 400), 'project');
    assert.equal(d.failureOf('name', 400), '');
    assert.equal(d.failureOf('terms_accepted', 400), '');
    assert.equal(d.failureOf(undefined, 500), '');
});

test('the step that fixes what failed says "Fix this", never "Done"; closing the guide gives its pill back', async () => {
    const { guide } = await fresh();
    let { wrap } = paint(guide, { keys: [key('anthropic', true), key('anthropic', false)], pools: [] });
    guide.openGuideAt('anthropic', 'key');
    const section = document.querySelector('[data-provider-guides]');
    assert.deepEqual(pills(section, 'anthropic'), ['fix', 'done', 'done'], 'another key of it works: still fix this one');
    const fix = q(q(row(section, 'anthropic'), '[data-guide-target]'), '[data-guide-pill]');
    assert.equal(fix.textContent.trim(), 'Fix this');
    assert.equal(fix.getAttribute('data-tone'), 'err', 'it draws the eye, and says so in words');
    toggle(section, 'anthropic').click();
    wrap.parentNode.removeChild(wrap);
    const again = paint(guide, { keys: [key('anthropic', true)], pools: [] }).section;
    assert.deepEqual(pills(again, 'anthropic'), ['done', 'done', 'done']);
});

test('closed and opened again in place, the guide has no stale "Fix this" mark', async () => {
    const { guide } = await fresh();
    paint(guide, { keys: [key('anthropic', true)], pools: [] });
    guide.openGuideAt('anthropic', 'key');
    let section = document.querySelector('[data-provider-guides]');
    q(row(section, 'anthropic'), '[data-guide-close]').click();
    section = document.querySelector('[data-provider-guides]');
    assert.equal(document.activeElement, toggle(section, 'anthropic'), 'focus back on the link');
    toggle(section, 'anthropic').click();
    section = document.querySelector('[data-provider-guides]');
    assert.deepEqual(pills(section, 'anthropic'), ['done', 'done', 'done']);
    assert.equal(targets(section), 0, 'no mark and no note (the shim reads one selector at a time)');
});

test('a page that cannot draw SVG still gets every guide, in words, never a crash', async () => {
    const { guide } = await fresh({ saved: '["google","vertex"]' });
    delete document.createElementNS;
    const { section } = paint(guide);
    assert.equal(section.querySelectorAll('[data-guide-picture]').length, 0);
    assert.equal(pills(section, 'google').length, 4, 'the steps are all there');
});


// ============================================== fix round (SUPERVISOR 2026-10-30 03:06)

test('a refusal\'s kind decides: the key\'s fault opens a guide; passing, unknown or odd kinds open none', async () => {
    const d = await data();
    assert.deepEqual(Array.from(d.KEY_REFUSALS), ['refused', 'wrong_provider']);
    assert.deepEqual(Array.from(d.PASSING_REFUSALS), ['no_answer', 'unsupported', 'malformed']);
    assert.equal(d.failureOf('api_key', 400, 'malformed'), '', 'an empty or too-long paste: no step fixes it');
    assert.equal(d.failureOf('api_key', 400, 'refused'), 'key');
    assert.equal(d.failureOf('api_key', 400, 'wrong_provider'), 'key');
    assert.equal(d.failureOf('api_key', 400, 'no_answer'), '', 'could not check just now: no step fixes it');
    assert.equal(d.failureOf('api_key', 400, 'unsupported'), '', 'cannot check those keys yet: no step fixes it');
    assert.equal(d.failureOf('api_key', 400, 'a_kind_from_a_newer_server'), '', 'a kind this page does not know');
    assert.equal(d.failureOf('api_key', 400, 42), '', 'an odd kind, never a crash');
    assert.equal(d.failureOf('api_key', 400), 'key', 'an older server with no kind: as before');
    assert.equal(d.failureOf('api_key', 400, null), 'key');
    assert.equal(d.failureOf('api_key', 400, ''), 'key');
    assert.equal(d.failureOf('vertex_project', 400), 'project');
    assert.equal(d.failureOf('vertex_project', 400, 'no_answer'), '', 'a passing kind wins over the field');
});

test('a Check key the server cannot do, or got no answer for, names no step', async () => {
    const d = await data();
    assert.equal(d.failureOfCheck({ ok: false, kind: 'unsupported' }), '');
    assert.equal(d.failureOfCheck({ ok: false, kind: 'network' }), '');
    assert.equal(d.failureOfCheck({ ok: false, kind: 'busy' }), '');
    assert.equal(d.failureOfCheck({ ok: false, kind: 'other' }), '', 'an older server\'s word for it');
});

test('proof of a fix is what works (or carries its project) by id, never counting the key that failed', async () => {
    const d = await data();
    const list = { keys: [key('anthropic', true), key('anthropic', false), key('google', true)],
        pools: [pool('vertex', [{ id: 'm1', vertex_project: 'p', last_check: { kind: 'ok' } }, { id: 'm2' }])] };
    assert.deepEqual(d.proofOf('anthropic', list, 'key'), ['key:k_anthropictrue']);
    assert.deepEqual(d.proofOf('anthropic', list, 'key', 'k_anthropictrue'), [], 'the failed key is left out');
    assert.deepEqual(d.proofOf('vertex', list, 'key'), ['member:pool_vertex:m1']);
    assert.deepEqual(d.proofOf('vertex', list, 'project'), ['member:pool_vertex:m1', 'project:pool_vertex:m1']);
    assert.deepEqual(d.proofOf('vertex', {}, 'project'), [], 'nothing loaded: no proof, never a crash');
});

function targets(section) {
    return section.querySelectorAll('[data-guide-target]').length + section.querySelectorAll('[data-guide-target-note]').length;
}

function repaint(list) {
    const old = document.querySelector('[data-provider-guides]');
    if (old && old.parentNode && old.parentNode.parentNode) old.parentNode.parentNode.removeChild(old.parentNode);
    return list;
}

test('"Fix this" clears when a re-read shows the failed key working now (fixed in another tab)', async () => {
    const { guide } = await fresh();
    const works = key('anthropic', true);
    const failed = { id: 'k_bad', provider: 'anthropic', last_check: { ok: false, kind: 'invalid' } };
    paint(guide, { keys: [works, failed], pools: [] });
    guide.openGuideAt('anthropic', 'key', { failedKey: 'k_bad' });
    assert.equal(targets(document.querySelector('[data-provider-guides]')), 2, 'marked');
    // negative: the same list read again (nothing fixed) keeps the mark
    let { section } = paint(guide, repaint({ keys: [works, failed], pools: [] }));
    assert.equal(targets(section), 2, 'nothing new works: still "Fix this"');
    assert.deepEqual(pills(section, 'anthropic'), ['fix', 'done', 'done']);
    // the key fixed elsewhere: its check now passes
    ({ section } = paint(guide, repaint({ keys: [works, { id: 'k_bad', provider: 'anthropic',
        last_check: { ok: true, kind: 'ok' } }], pools: [] })));
    assert.equal(targets(section), 0, 'the mark clears');
    assert.deepEqual(pills(section, 'anthropic'), ['done', 'done', 'done']);
    assert.equal(panel(section, 'anthropic').hidden, false, 'the guide stays open where the person is reading');
});

test('"Fix this" stays through a saved key that does not work, and clears once one works', async () => {
    const { guide } = await fresh();
    paint(guide);
    guide.openGuideAt('google', 'key', { quiet: true });   // a dialog's refusal: nothing was saved
    let { section } = paint(guide, repaint({ keys: [key('google', false)], pools: [] }));
    assert.equal(targets(section), 2, 'saved is not fixed');
    ({ section } = paint(guide, repaint({ keys: [key('google', true)], pools: [] })));
    assert.equal(targets(section), 0);
});

test('the failed key\'s own stale "works" answer never counts as the fix', async () => {
    const { guide } = await fresh();
    const was = key('xai', true);   // the list still shows its last good answer
    paint(guide, { keys: [was], pools: [] });
    guide.openGuideAt('xai', 'key', { failedKey: was.id });
    let { section } = paint(guide, repaint({ keys: [{ id: was.id, provider: 'xai',
        last_check: { ok: false, kind: 'invalid' } }], pools: [] }));
    assert.equal(targets(section), 2);
    ({ section } = paint(guide, repaint({ keys: [was], pools: [] })));
    assert.equal(targets(section), 0, 'working again after the failure: fixed');
});

test('a project refusal clears once a pool key carries its project', async () => {
    const { guide } = await fresh();
    paint(guide);
    guide.openGuideAt('vertex', 'project', { quiet: true });
    let { section } = paint(guide, repaint({ keys: [], pools: [pool('vertex', [{ id: 'm1', vertex_project: '' }])] }));
    assert.equal(targets(section), 2, 'negative: a pool key with no project');
    ({ section } = paint(guide, repaint({ keys: [], pools: [pool('vertex', [{ id: 'm1', vertex_project: 'proj-1' }])] })));
    assert.equal(targets(section), 0);
});

test('Settings closed: nothing is re-read and the timer stops; shown again, it starts again', async () => {
    const { guide } = await fresh({ saved: '["google"]' });
    const timers = [];
    let reloads = 0;
    const observers = [];
    global.ResizeObserver = class {
        constructor(cb) { this.cb = cb; this.on = true; observers.push(this); }
        observe(node) { this.node = node; }
        disconnect() { this.on = false; }
    };
    try {
        const { section } = paint(guide, EMPTY, { schedule(fn) { timers.push(fn); }, reload() { reloads += 1; } });
        let rects = [];
        section.getClientRects = () => rects;   // Settings closed: the section draws nothing
        assert.equal(timers.length, 1);
        timers.shift()();
        assert.equal(reloads, 0, 'closed: no re-read');
        assert.equal(timers.length, 0, 'and no timer re-armed');
        assert.equal(observers.length, 1, 'it waits to be shown');
        assert.equal(observers[0].node, section);
        observers[0].cb([]);   // a size change while still closed
        assert.equal(timers.length, 0, 'still closed: still asleep');
        rects = [{ width: 600, height: 40 }];   // Settings opened again
        observers[0].cb([]);
        assert.equal(observers[0].on, false, 'woken once, it stops watching');
        assert.equal(timers.length, 1, 'the timer starts again');
        timers.shift()();
        assert.equal(reloads, 1, 'shown: re-read');
    } finally {
        delete global.ResizeObserver;
    }
});

test('Settings closed with no way to watch its size: the next paint starts the timer again', async () => {
    const { guide } = await fresh({ saved: '["google"]' });
    const timers = [];
    let reloads = 0;
    const opts = { schedule(fn) { timers.push(fn); }, reload() { reloads += 1; } };
    const { section } = paint(guide, EMPTY, opts);
    section.getClientRects = () => [];
    timers.shift()();
    assert.equal(timers.length, 0);
    paint(guide, repaint(EMPTY), opts);   // Settings opened: the keys surface paints again
    assert.equal(timers.length, 1);
    timers.shift()();
    assert.equal(reloads, 1);
});

function scrollSpy() {
    const calls = [];
    const make = document.createElement.bind(document);
    document.createElement = function (tag) {
        const node = make(tag);
        node.scrollIntoView = function (o) { calls.push(o); };
        return node;
    };
    return calls;
}

test('a failed Check key opens the guide without scrolling away from its row; a dialog\'s refusal may', async () => {
    const { guide } = await fresh();
    const calls = scrollSpy();
    paint(guide);
    guide.openGuideAt('anthropic', 'key', { lead: 'Anthropic turned this key down.' });
    assert.equal(calls.length, 0, 'the Check key path never scrolls');
    assert.ok(document.querySelector('[data-guide-target]'), 'but it opens at the step');
    guide.openGuideAt('vertex', 'project', { quiet: true, scroll: true });
    assert.equal(calls.length, 1, 'the dialog path brings the step into view');
    assert.deepEqual(calls[0], { block: 'nearest' });
});

test('Check key gives keyboard focus back to its button when the check is done; never takes it back', async () => {
    // a disabled button drops focus to the page (a browser does; the shim is told to)
    let { node } = await checkRow({ ok: false, kind: 'invalid', reason: 'Google turned this key down.' }, true,
        () => { document.activeElement = document.body; });
    assert.equal(document.activeElement, q(node, '[data-key-check]'), 'back on the row the person used');
    // negative: the person moved on while it ran -- focus stays where they went
    let other = null;
    ({ node } = await checkRow({ ok: true, kind: 'ok', reason: 'This key works.' }, true, () => {
        other = document.createElement('button');
        document.body.appendChild(other);
        other.focus();
    }));
    assert.equal(document.activeElement, other);
});
