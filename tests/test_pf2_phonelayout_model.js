/*
 * PF-2 phonelayout-model -- wiring the Model sheet cannot skip.
 *
 * Run: node --test tests/test_pf2_phonelayout_model.js
 *
 * The CDP suite in tests/test_pf2_phonelayout_model.py is the done-test
 * (mocked stream, both directions). This file catches an orphan module:
 * a sheet file that never loads, or a parallel model map next to
 * setChatActiveModel.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const read = (...parts) => fs.readFileSync(path.join(ROOT, ...parts), 'utf-8');
const SHEET_PATH = path.join(ROOT, 'js', 'components', 'phone-model-sheet.js');

const INDEX = read('index.html');
const SHELL = read('js', 'components', 'phone-shell.js');

test('index.html loads the model sheet after the phone shell', () => {
    const shellAt = INDEX.indexOf('js/components/phone-shell.js');
    const sheetAt = INDEX.indexOf('js/components/phone-model-sheet.js');
    assert.ok(shellAt !== -1, 'phone-shell.js is missing from index.html');
    assert.ok(sheetAt !== -1, 'phone-model-sheet.js is missing from index.html');
    assert.ok(sheetAt > shellAt, 'phone-model-sheet.js must load after phone-shell.js');
});

test('the model sheet module exists and writes setChatActiveModel, not a parallel map', () => {
    assert.ok(fs.existsSync(SHEET_PATH), 'js/components/phone-model-sheet.js is missing');
    const sheet = fs.readFileSync(SHEET_PATH, 'utf-8');
    assert.ok(/setChatActiveModel/.test(sheet),
        'the sheet must call the desktop per-chat model writer');
    assert.ok(!/_phoneActiveModels|_hrPhoneModels/.test(sheet),
        'a parallel phone-only model map is a second source of truth');
    assert.ok(!/getElementById\(['"]hr-sheet-body['"]\)[\s\S]{0,120}textContent\s*=\s*['"]{2}/.test(sheet),
        'fill must not wipe #hr-sheet-body; PF-1 may host siblings there');
});

test('model sheet css cannot restyle the desktop', () => {
    assert.ok(fs.existsSync(path.join(ROOT, 'js', 'components', 'phone-model-sheet.css')),
        'phone-model-sheet.css is missing');
    const css = read('js', 'components', 'phone-model-sheet.css');
    const unscoped = [];
    const rulePattern = /([^{]+)\{/g;
    let match;
    while ((match = rulePattern.exec(css)) !== null) {
        const head = match[1].replace(/\/\*[\s\S]*?\*\//g, '');
        const selectorPart = head.split('}').pop().trim();
        if (!selectorPart || selectorPart.startsWith('@') || selectorPart.startsWith(':root')) { continue; }
        selectorPart.split(',').forEach((selector) => {
            const one = selector.trim();
            if (!one) { return; }
            const ownName = /^(#hr-|\.hr-)/.test(one);
            if (!ownName) { unscoped.push(one); }
        });
    }
    assert.deepStrictEqual(unscoped, [],
        'these selectors can reach the DESKTOP layout:\n  ' + unscoped.join('\n  '));
});
