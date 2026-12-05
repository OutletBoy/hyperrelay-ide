/*
 * sf-1 contact sheet: Model & providers at 1280 and 390x844.
 * Run: node --test tests/settings_redesign/test_sf1_contact_sheet.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..', '..');
const EVIDENCE = path.join(ROOT, 'docs', 'superpowers', 'handbacks', 'sf-1-evidence');
const SHEET = path.join(EVIDENCE, 'contact-sheet.html');
const DESK = path.join(EVIDENCE, 'model-providers--desktop-1280.png');
const PHONE = path.join(EVIDENCE, 'model-providers--phone-390x844.png');

test('contact sheet exists for Model & providers both layouts', () => {
    assert.ok(fs.existsSync(SHEET), 'sf-1-evidence/contact-sheet.html is missing');
    const html = fs.readFileSync(SHEET, 'utf8');
    assert.ok(html.indexOf('model-providers--desktop-1280.png') !== -1,
        'desktop 1280 tile missing from the contact sheet');
    assert.ok(html.indexOf('model-providers--phone-390x844.png') !== -1,
        'phone 390x844 tile missing from the contact sheet');
    assert.ok(fs.existsSync(DESK), 'desktop png missing');
    assert.ok(fs.existsSync(PHONE), 'phone png missing');
    assert.ok(fs.statSync(DESK).size > 1000, 'desktop png looks empty');
    assert.ok(fs.statSync(PHONE).size > 1000, 'phone png looks empty');
});
